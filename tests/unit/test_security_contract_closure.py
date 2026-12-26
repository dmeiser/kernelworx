"""Closure guards for the four separately-maintained security surfaces.

Why this file exists: the GraphQL schema (``tofu/application/schema/schema.graphql``),
the AppSync resolver wiring (``tofu/application/modules/appsync/*.tf``), the
Lambda execution-role maps, and the handler table environment variables are
each maintained in a different file with a different tool, and nothing in the
deploy pipeline proves they agree. A schema field added without a resolver, a
root field that accidentally carries ``@aws_api_key``, a new Lambda function
missing from an environment's ``lambda_domain_role_arns`` map, or a handler
reading a table whose ``<ATTR>_TABLE_NAME`` variable is not wired into the
Lambda module all deploy silently and widen or break the security posture.

These guards parse every surface with the real parser for its format
(python-hcl2 for HCL, a minimal SDL reader for the schema, ``ast`` for Python
— the same semantic-model pattern as test_admin_resolver_wiring.py and
test_public_api_key_surface.py) and assert closure in both directions, so a
drift fails here instead of surfacing as a production incident. The manifest
side of the same surface (contract vocabulary, operation-to-contract mapping)
is pinned in security_fidelity_manifest.py and proven in
test_security_fidelity_proof.py; this file pins the infrastructure wiring.
"""

from __future__ import annotations

import ast
import re
from pathlib import Path
from typing import Any

import hcl2

from tests.unit.security_fidelity_manifest import PUBLIC_API_KEY_OPERATIONS

REPO_ROOT = Path(__file__).resolve().parents[2]
SCHEMA_GRAPHQL = REPO_ROOT / "tofu" / "application" / "schema" / "schema.graphql"
APPSYNC_MODULE = REPO_ROOT / "tofu" / "application" / "modules" / "appsync"
LAMBDA_MAIN = REPO_ROOT / "tofu" / "application" / "modules" / "lambda" / "main.tf"
IAM_MAIN = REPO_ROOT / "tofu" / "application" / "modules" / "iam" / "main.tf"
DYNAMODB_UTIL = REPO_ROOT / "src" / "utils" / "dynamodb.py"
HANDLERS_DIR = REPO_ROOT / "src" / "handlers"
ENVIRONMENTS = ("dev", "prod", "ephemeral")

# The multi-auth rule (schema.graphql's own comment above the Public* types):
# every object type reachable from an @aws_api_key root field must itself
# carry @aws_api_key at type level, and no other type may. The six names are
# the complete public-order surface; anything else carrying the directive
# would widen the anonymous-reachable type graph.
EXPECTED_API_KEY_OBJECT_TYPES = frozenset(
    {
        "PublicOrderOffer",
        "PublicProduct",
        "PublicPaymentMethod",
        "PublicLineItem",
        "PublicOrderReceipt",
        "PublicOrderReceiptLookup",
    }
)

API_KEY_DIRECTIVE = "@aws_api_key"


def _norm(value: Any) -> Any:
    """Decode a python-hcl2 scalar: strip its quote wrapper and ${...} interpolation."""
    if isinstance(value, str):
        if value.startswith('"') and value.endswith('"'):
            value = value[1:-1]
        if value.startswith("${") and value.endswith("}"):
            value = value[2:-1]
    return value


def _load_hcl(path: Path) -> dict[str, Any]:
    with path.open() as handle:
        return hcl2.load(handle)


def _strip_sdl_noise(text: str) -> str:
    """Remove docstrings and comments so only schema syntax remains.

    Docstrings go first because they legitimately contain ``#`` (the
    ``ACCOUNT#``-style ID prefixes); after they are gone, every remaining
    ``#`` starts a comment, and the schema carries no string literals outside
    docstrings, so a line-wise comment strip cannot eat syntax.
    """
    text = re.sub(r'"""[\s\S]*?"""', '""', text)
    return re.sub(r"#[^\n]*", "", text)


def parse_schema_root_fields(schema_text: str) -> dict[str, list[str]]:
    """Return {"Query": [...], "Mutation": [...]} root field names, in declaration order.

    A field declaration starts at two-space indentation with ``name(`` or
    ``name:``; argument lines and the ``): Type`` continuation lines of
    multi-argument fields are deeper or start with ``)``, so they cannot be
    mistaken for fields. This is the parser test_security_fidelity_proof.py
    imports to compare the manifest against the real schema.
    """
    cleaned = _strip_sdl_noise(schema_text)
    roots: dict[str, list[str]] = {}
    for root_name in ("Query", "Mutation"):
        block = re.search(rf"^type {root_name} \{{(?P<body>.*?)^\}}", cleaned, re.MULTILINE | re.DOTALL)
        if block is None:
            raise AssertionError(f"schema.graphql declares no type {root_name} block")
        body = block.group("body")
        starts = list(re.finditer(r"^  (\w+)\s*[:(]", body, re.MULTILINE))
        roots[root_name] = [match.group(1) for match in starts]
    return roots


def _root_field_directives(schema_text: str) -> dict[str, set[str]]:
    """Map every root field name to the directives carried on its declaration.

    Directives on a multi-argument field land on the ``): Type @directive``
    continuation line, so the scan is per field chunk (field start through
    the next field start), not per line.
    """
    cleaned = _strip_sdl_noise(schema_text)
    directives: dict[str, set[str]] = {}
    for root_name in ("Query", "Mutation"):
        block = re.search(rf"^type {root_name} \{{(?P<body>.*?)^\}}", cleaned, re.MULTILINE | re.DOTALL)
        assert block is not None, f"schema.graphql declares no type {root_name} block"
        body = block.group("body")
        starts = list(re.finditer(r"^  (\w+)\s*[:(]", body, re.MULTILINE))
        for index, match in enumerate(starts):
            chunk = body[match.start() : starts[index + 1].start() if index + 1 < len(starts) else len(body)]
            found = {API_KEY_DIRECTIVE} if API_KEY_DIRECTIVE in chunk else set()
            directives[match.group(1)] = found
    return directives


def _object_type_directives(schema_text: str) -> dict[str, set[str]]:
    """Map every object type name to the directives on its declaration line.

    Only ``type`` declarations are object types in this schema; enums, inputs,
    and scalars cannot carry field-level directives, and the total-occurrence
    guard below proves no @aws_api_key hides on any of them.
    """
    cleaned = _strip_sdl_noise(schema_text)
    directives: dict[str, set[str]] = {}
    for match in re.finditer(r"^type\s+(?P<name>\w+)(?P<directives>[^{]*)\{", cleaned, re.MULTILINE):
        name = match.group("name")
        found = {API_KEY_DIRECTIVE} if API_KEY_DIRECTIVE in match.group("directives") else set()
        directives[name] = found
    return directives


def _appsync_resolvers() -> list[tuple[str, str, str]]:
    """(resource label, root type, field) for every aws_appsync_resolver in the module."""
    found: list[tuple[str, str, str]] = []
    for path in sorted(APPSYNC_MODULE.glob("*.tf")):
        doc = _load_hcl(path)
        for block in doc.get("resource", []):
            for type_name, named in block.items():
                if _norm(type_name) != "aws_appsync_resolver":
                    continue
                for label, attrs in named.items():
                    found.append((_norm(label), _norm(attrs.get("type", "")), _norm(attrs.get("field", ""))))
    return found


def _lambda_locals() -> dict[str, Any]:
    """The lambda module's merged locals map (function maps, admin key lists, common_env)."""
    doc = _load_hcl(LAMBDA_MAIN)
    merged: dict[str, Any] = {}
    for entry in doc.get("locals", []):
        merged.update(entry)
    return {_norm(key): value for key, value in merged.items()}


def _environment_domain_role_arns(env: str) -> dict[str, str]:
    """The lambda_domain_role_arns map an environment passes to the lambda module."""
    doc = _load_hcl(REPO_ROOT / "tofu" / "application" / "environments" / env / "main.tf")
    for block in doc.get("module", []):
        for module_name, body in block.items():
            if _norm(module_name) != "lambda":
                continue
            arns = body.get("lambda_domain_role_arns", {})
            assert isinstance(arns, dict), f"{env}: lambda_domain_role_arns must be a map"
            return {_norm(key): _norm(value) for key, value in arns.items()}
    raise AssertionError(f'{env}/main.tf declares no module "lambda" block')


def _iam_output_names() -> set[str]:
    """Every output name the iam module declares."""
    doc = _load_hcl(IAM_MAIN)
    names: set[str] = set()
    for entry in doc.get("output", []):
        for name in entry:
            names.add(_norm(name))
    return names


def _table_accessor_map(source: str) -> dict[str, str]:
    """Map each TableAccessor property name to the table key it resolves.

    Parsed from the real source so the manifest of table accessors can never
    drift from src/utils/dynamodb.py: a property is an accessor when it is
    decorated @property and its body calls ``self._get_table("<key>")``.
    """
    tree = ast.parse(source)
    accessors: dict[str, str] = {}
    for node in ast.walk(tree):
        if not isinstance(node, ast.ClassDef) or node.name != "TableAccessor":
            continue
        for item in node.body:
            if not isinstance(item, ast.FunctionDef):
                continue
            if not any(isinstance(dec, ast.Name) and dec.id == "property" for dec in item.decorator_list):
                continue
            for sub in ast.walk(item):
                if (
                    isinstance(sub, ast.Call)
                    and isinstance(sub.func, ast.Attribute)
                    and sub.func.attr == "_get_table"
                    and sub.args
                    and isinstance(sub.args[0], ast.Constant)
                    and isinstance(sub.args[0].value, str)
                ):
                    accessors[item.name] = sub.args[0].value
    return accessors


def _handler_table_references() -> set[str]:
    """Every ``tables.<attr>`` accessed in src/handlers/*.py, by AST not by grep.

    AST keeps the scan honest: a mention of ``tables.orders`` inside a comment
    or a docstring is not an access, and an access spelled through an imported
    alias still resolves to the ``tables`` Name node.
    """
    referenced: set[str] = set()
    for path in sorted(HANDLERS_DIR.glob("*.py")):
        tree = ast.parse(path.read_text())
        for node in ast.walk(tree):
            if isinstance(node, ast.Attribute) and isinstance(node.value, ast.Name) and node.value.id == "tables":
                referenced.add(node.attr)
    return referenced


def _handler_table_env_literals() -> set[str]:
    """``<NAME>_TABLE_NAME`` string constants in the handlers.

    Some handlers bypass the tables singleton and call
    ``get_required_env("<NAME>_TABLE_NAME")`` directly (admin_user_reads.py,
    list_catalogs_in_use.py, admin_user_operations.py); those names are the
    same wiring contract through a different access path and must be wired in
    the Lambda module just the same.
    """
    pattern = re.compile(r"^[A-Z][A-Z0-9_]*_TABLE_NAME$")
    literals: set[str] = set()
    for path in sorted(HANDLERS_DIR.glob("*.py")):
        tree = ast.parse(path.read_text())
        for node in ast.walk(tree):
            if isinstance(node, ast.Constant) and isinstance(node.value, str) and pattern.match(node.value):
                literals.add(node.value)
    return literals


def test_every_schema_root_field_has_exactly_one_resolver() -> None:
    parsed = parse_schema_root_fields(SCHEMA_GRAPHQL.read_text())
    schema_fields = set(parsed["Query"]) | set(parsed["Mutation"])
    resolver_fields = {field for _, root_type, field in _appsync_resolvers() if root_type in ("Query", "Mutation")}
    missing = sorted(schema_fields - resolver_fields)
    orphans = sorted(resolver_fields - schema_fields)
    assert not missing, f"schema root fields with no aws_appsync_resolver in the appsync module: {missing}"
    assert not orphans, f"aws_appsync_resolver resources for fields the schema does not declare: {orphans}"


def test_api_key_root_operations_are_exactly_the_public_surface() -> None:
    schema_text = SCHEMA_GRAPHQL.read_text()
    with_api_key = {
        field for field, directives in _root_field_directives(schema_text).items() if API_KEY_DIRECTIVE in directives
    }
    assert with_api_key == set(PUBLIC_API_KEY_OPERATIONS), (
        f"root fields carrying {API_KEY_DIRECTIVE} must be exactly the public-order surface; "
        f"found {sorted(with_api_key)}, expected {sorted(PUBLIC_API_KEY_OPERATIONS)}"
    )


def test_api_key_object_types_are_exactly_the_public_types() -> None:
    schema_text = SCHEMA_GRAPHQL.read_text()
    with_api_key = {
        name for name, directives in _object_type_directives(schema_text).items() if API_KEY_DIRECTIVE in directives
    }
    assert with_api_key == EXPECTED_API_KEY_OBJECT_TYPES, (
        f"object types carrying {API_KEY_DIRECTIVE} must be exactly the six Public* types; "
        f"found {sorted(with_api_key)}, expected {sorted(EXPECTED_API_KEY_OBJECT_TYPES)}"
    )


def test_api_key_directive_appears_nowhere_else_in_the_schema() -> None:
    schema_text = _strip_sdl_noise(SCHEMA_GRAPHQL.read_text())
    total = schema_text.count(API_KEY_DIRECTIVE)
    expected = len(EXPECTED_API_KEY_OBJECT_TYPES) + len(PUBLIC_API_KEY_OPERATIONS)
    assert total == expected, (
        f"{API_KEY_DIRECTIVE} occurs {total} times in the schema syntax but the six Public* types "
        f"plus the three public root fields account for {expected}; a directive on an input, enum, "
        f"scalar, or non-root field would widen the anonymous-reachable surface"
    )


def test_every_non_admin_function_key_has_a_domain_role_entry_in_every_environment() -> None:
    local = _lambda_locals()
    function_keys = {_norm(key) for key in local["functions"]}
    trigger_keys = {_norm(key) for key in local["trigger_functions"]}
    admin_keys = {_norm(key) for key in local["admin_function_keys"]} | {
        _norm(key) for key in local["admin_trigger_keys"]
    }
    non_admin = (function_keys | trigger_keys) - admin_keys
    assert non_admin, "the admin key lists must not cover every function; a vacuous non_admin set proves nothing"

    iam_outputs = _iam_output_names()
    for env in ENVIRONMENTS:
        arns = _environment_domain_role_arns(env)
        missing = sorted(non_admin - set(arns))
        assert not missing, (
            f"{env}: non-admin Lambda function keys missing from lambda_domain_role_arns "
            f"(tofu plan fails loudly on the direct map index): {missing}"
        )
        stale = sorted(set(arns) - (function_keys | trigger_keys))
        assert not stale, f"{env}: lambda_domain_role_arns entries for functions that do not exist: {stale}"
        referenced = {value.split(".")[-1] for value in arns.values()}
        unknown = sorted(referenced - iam_outputs)
        assert not unknown, f"{env}: role ARNs reference iam outputs the iam module does not declare: {unknown}"


def test_handler_table_accessors_are_wired_as_lambda_environment_variables() -> None:
    dynamodb_source = DYNAMODB_UTIL.read_text()
    accessors = _table_accessor_map(dynamodb_source)
    assert accessors, (
        "no TableAccessor properties found in src/utils/dynamodb.py; the parser no longer matches the source"
    )

    # Pin the naming convention itself: the accessor resolves its table through
    # get_required_env(f"<KEY>.upper()_TABLE_NAME"), so the variable name a
    # handler needs is derived from dynamodb.py, never assumed here.
    tree = ast.parse(dynamodb_source)
    get_table = next(
        (node for node in ast.walk(tree) if isinstance(node, ast.FunctionDef) and node.name == "_get_table"), None
    )
    assert get_table is not None, "src/utils/dynamodb.py no longer defines TableAccessor._get_table"
    segment = ast.get_source_segment(dynamodb_source, get_table)
    assert segment is not None and "_TABLE_NAME" in segment and ".upper()" in segment, (
        "the env-var naming convention in TableAccessor._get_table changed; this guard derives "
        "variable names from it and must be updated in lockstep"
    )

    common_env = {_norm(key) for key in _lambda_locals()["common_env"]}
    unwired: list[str] = []
    for attr in sorted(_handler_table_references()):
        key = accessors.get(attr)
        assert key is not None, f"handlers access tables.{attr}, which is not a TableAccessor property"
        env_var = f"{key.upper()}_TABLE_NAME"
        if env_var not in common_env:
            unwired.append(f"tables.{attr} -> {env_var}")
    assert not unwired, (
        f"handler table accesses with no *_TABLE_NAME variable in the lambda module's common_env: {unwired}"
    )


def test_direct_table_name_env_literals_are_wired() -> None:
    common_env = {_norm(key) for key in _lambda_locals()["common_env"]}
    unwired = sorted(_handler_table_env_literals() - common_env)
    assert not unwired, (
        f"handlers reference these *_TABLE_NAME environment variables directly "
        f"(get_required_env literals) but the lambda module wires none of them: {unwired}"
    )

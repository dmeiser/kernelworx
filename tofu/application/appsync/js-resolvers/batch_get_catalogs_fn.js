import { util, runtime } from '@aws-appsync/utils';
import { extractUniqueCatalogIds, attachCatalogs } from './lib/batch_catalogs.js';

const tableName = '${table_name}';

const BATCH_GET_LIMIT = 100;

function isNameStart(ch) {
    return (ch >= 'A' && ch <= 'Z') || (ch >= 'a' && ch <= 'z') || ch === '_';
}

function isNameContinue(ch) {
    return isNameStart(ch) || (ch >= '0' && ch <= '9');
}

function tokenizeSelectionGraphQL(source) {
    const tokens = [];
    let mode = 'normal';
    let word = '';
    let wordKind = '';
    let blockTail = '';
    let stringEscaped = false;
    let failed = false;

    const flushWord = () => {
        if (word.length > 0) {
            tokens.push({ kind: wordKind, value: word });
            word = '';
            wordKind = '';
        }
    };

    const handleNormal = (ch) => {
        if (ch === ' ' || ch === '\t' || ch === '\r' || ch === '\n' || ch === ',') {
            flushWord();
        } else if (ch === '#') {
            flushWord();
            mode = 'comment';
        } else if (ch === '"') {
            flushWord();
            mode = 'quote1';
        } else if (ch === '.') {
            flushWord();
            mode = 'dot1';
        } else if (ch === '{' || ch === '}' || ch === '(' || ch === ')' || ch === ':' || ch === '@') {
            flushWord();
            tokens.push({ kind: 'symbol', value: ch });
        } else if (word.length > 0) {
            if (wordKind === 'name' && isNameContinue(ch)) {
                word = word + ch;
            } else if (wordKind === 'other') {
                word = word + ch;
            } else {
                failed = true;
            }
        } else if (isNameStart(ch)) {
            word = ch;
            wordKind = 'name';
        } else {
            word = ch;
            wordKind = 'other';
        }
    };

    for (const ch of source) {
        if (failed) {
            // Stop mutating state after the first lex error.
        } else if (mode === 'comment') {
            if (ch === '\n' || ch === '\r') {
                mode = 'normal';
            }
        } else if (mode === 'string') {
            if (stringEscaped) {
                stringEscaped = false;
            } else if (ch === '\\') {
                stringEscaped = true;
            } else if (ch === '"') {
                tokens.push({ kind: 'string', value: '' });
                mode = 'normal';
            } else if (ch === '\n' || ch === '\r') {
                failed = true;
            }
        } else if (mode === 'block') {
            blockTail = (blockTail + ch).slice(-4);
            if (blockTail.endsWith('"""') && blockTail !== '\\"""') {
                tokens.push({ kind: 'string', value: '' });
                blockTail = '';
                mode = 'normal';
            }
        } else if (mode === 'quote1') {
            if (ch === '"') {
                mode = 'quote2';
            } else if (ch === '\\') {
                stringEscaped = true;
                mode = 'string';
            } else if (ch === '\n' || ch === '\r') {
                failed = true;
            } else {
                stringEscaped = false;
                mode = 'string';
            }
        } else if (mode === 'quote2') {
            if (ch === '"') {
                blockTail = '';
                mode = 'block';
            } else {
                tokens.push({ kind: 'string', value: '' });
                mode = 'normal';
                handleNormal(ch);
            }
        } else if (mode === 'dot1') {
            if (ch === '.') {
                mode = 'dot2';
            } else {
                failed = true;
            }
        } else if (mode === 'dot2') {
            if (ch === '.') {
                tokens.push({ kind: 'spread', value: '...' });
                mode = 'normal';
            } else {
                failed = true;
            }
        } else {
            handleNormal(ch);
        }
    }

    if (failed) {
        return null;
    }
    if (mode === 'quote2') {
        tokens.push({ kind: 'string', value: '' });
        mode = 'normal';
    }
    if (mode !== 'normal' && mode !== 'comment') {
        return null;
    }
    flushWord();
    return tokens;
}

function parseSelectionSetGraphQL(source) {
    const tokens = tokenizeSelectionGraphQL(source);
    if (!tokens || tokens.length === 0 || tokens[0].kind !== 'symbol' || tokens[0].value !== '{') {
        return null;
    }
    const stack = [];
    const paths = {};
    const spreadParents = {};
    let state = 'start';
    let parenDepth = 0;
    let returnState = 'field';
    let directiveReturnState = 'field';
    let pendingName = '';
    let lastPath = '';
    let failed = false;

    const commitField = (fieldName) => {
        const parent = stack[stack.length - 1];
        lastPath = parent ? parent + '/' + fieldName : fieldName;
        paths[lastPath] = true;
    };

    for (const token of tokens) {
        const isSym = token.kind === 'symbol';
        const isName = token.kind === 'name';
        const isSpread = token.kind === 'spread';
        let consumed = false;

        if (failed) {
            consumed = true;
        } else if (state === 'done') {
            failed = true;
            consumed = true;
        } else if (parenDepth > 0) {
            if (isSym && token.value === '(') {
                parenDepth = parenDepth + 1;
            } else if (isSym && token.value === ')') {
                parenDepth = parenDepth - 1;
                if (parenDepth === 0) {
                    state = returnState;
                }
            }
            consumed = true;
        } else if (state === 'start') {
            if (isSym && token.value === '{') {
                stack.push('');
                state = 'field';
            } else {
                failed = true;
            }
            consumed = true;
        } else if (state === 'directiveName') {
            if (isName) {
                state = 'afterDirectiveName';
            } else {
                failed = true;
            }
            consumed = true;
        } else if (state === 'aliasTarget') {
            if (isName) {
                commitField(token.value);
                state = 'afterField';
            } else {
                failed = true;
            }
            consumed = true;
        } else if (state === 'inlineType') {
            if (isName) {
                state = 'inlineBrace';
            } else {
                failed = true;
            }
            consumed = true;
        } else if (state === 'spread') {
            if (isName && token.value === 'on') {
                state = 'inlineType';
            } else if (isName) {
                spreadParents[stack[stack.length - 1]] = true;
                state = 'afterNamedSpread';
            } else if (isSym && token.value === '@') {
                directiveReturnState = 'inlineBrace';
                state = 'directiveName';
            } else if (isSym && token.value === '{') {
                stack.push(stack[stack.length - 1]);
                state = 'field';
            } else {
                failed = true;
            }
            consumed = true;
        }

        if (!consumed && state === 'afterDirectiveName') {
            if (isSym && token.value === '(') {
                parenDepth = 1;
                returnState = directiveReturnState;
                consumed = true;
            } else if (isSym && token.value === '@') {
                state = 'directiveName';
                consumed = true;
            } else {
                state = directiveReturnState;
            }
        }
        if (!consumed && state === 'afterName') {
            if (isSym && token.value === ':') {
                state = 'aliasTarget';
                consumed = true;
            } else {
                commitField(pendingName);
                state = 'afterField';
            }
        }
        if (!consumed && state === 'afterField') {
            if (isSym && token.value === '(') {
                parenDepth = 1;
                returnState = 'afterField';
                consumed = true;
            } else if (isSym && token.value === '@') {
                directiveReturnState = 'afterField';
                state = 'directiveName';
                consumed = true;
            } else if (isSym && token.value === '{') {
                stack.push(lastPath);
                state = 'field';
                consumed = true;
            } else {
                state = 'field';
            }
        }
        if (!consumed && state === 'afterNamedSpread') {
            if (isSym && token.value === '@') {
                directiveReturnState = 'afterNamedSpread';
                state = 'directiveName';
                consumed = true;
            } else {
                state = 'field';
            }
        }
        if (!consumed && state === 'inlineBrace') {
            if (isSym && token.value === '@') {
                directiveReturnState = 'inlineBrace';
                state = 'directiveName';
            } else if (isSym && token.value === '{') {
                stack.push(stack[stack.length - 1]);
                state = 'field';
            } else {
                failed = true;
            }
            consumed = true;
        }
        if (!consumed && state === 'field') {
            if (isSym && token.value === '}') {
                stack.pop();
                state = stack.length === 0 ? 'done' : 'field';
            } else if (isSpread) {
                state = 'spread';
            } else if (isName) {
                pendingName = token.value;
                state = 'afterName';
            } else {
                failed = true;
            }
        }
    }

    if (failed || parenDepth > 0 || state !== 'done') {
        return null;
    }
    return { paths: paths, spreadParents: spreadParents };
}

function stripSelectionPrefix(entries, rootField, dropRoot) {
    const prefix = rootField + '/';
    const stripped = {};
    for (const key of Object.keys(entries)) {
        if (key === rootField) {
            if (!dropRoot) {
                stripped[''] = true;
            }
        } else if (key.indexOf(prefix) === 0) {
            stripped[key.slice(prefix.length)] = true;
        } else {
            stripped[key] = true;
        }
    }
    return stripped;
}

function normalizeSelectionRoot(parsed, rootField) {
    if (typeof rootField !== 'string' || !rootField || parsed.spreadParents['']) {
        return parsed;
    }
    const prefix = rootField + '/';
    let hasRoot = !!parsed.paths[rootField];
    if (!hasRoot) {
        for (const key of Object.keys(parsed.paths)) {
            if (key.indexOf(prefix) === 0) {
                hasRoot = true;
            }
        }
    }
    if (!hasRoot) {
        return parsed;
    }
    return {
        paths: stripSelectionPrefix(parsed.paths, rootField, true),
        spreadParents: stripSelectionPrefix(parsed.spreadParents, rootField, false),
    };
}

function selectsCatalog(ctx) {
    const info = ctx && ctx.info;
    const graphqlSelection = info && info.selectionSetGraphQL;
    if (typeof graphqlSelection !== 'string') {
        return true;
    }
    const parsed = parseSelectionSetGraphQL(graphqlSelection);
    if (!parsed) {
        return true;
    }
    const rootField = info.fieldName;
    const normalized = normalizeSelectionRoot(parsed, rootField);
    if ((typeof rootField !== 'string' || !rootField) && !normalized.paths['campaigns'] && !normalized.spreadParents['']) {
        return true;
    }
    if (normalized.paths['campaigns/catalog']) {
        return true;
    }
    return !!(normalized.spreadParents[''] || normalized.spreadParents['campaigns']);
}

export function request(ctx) {
    const connection = ctx.prev.result || null;
    if (!selectsCatalog(ctx)) {
        return runtime.earlyReturn(connection);
    }
    const campaigns = connection && Array.isArray(connection.campaigns) ? connection.campaigns : [];
    const catalogIds = extractUniqueCatalogIds(campaigns);

    if (catalogIds.length === 0) {
        return runtime.earlyReturn(connection);
    }

    if (catalogIds.length > BATCH_GET_LIMIT) {
        util.error('Too many catalogs to batch fetch (' + catalogIds.length + ')', 'BadRequest');
    }

    const keys = [];
    for (const catalogId of catalogIds) {
        keys.push(util.dynamodb.toMapValues({ catalogId: catalogId }));
    }

    return {
        operation: 'BatchGetItem',
        tables: {
            [tableName]: { keys: keys }
        }
    };
}

export function response(ctx) {
    if (ctx.error) {
        util.error(ctx.error.message, ctx.error.type);
    }

    const tableData = ctx.result && ctx.result.data ? ctx.result.data[tableName] : null;
    const unprocessed = ctx.result && ctx.result.unprocessedKeys ? ctx.result.unprocessedKeys[tableName] : null;
    if (unprocessed && unprocessed.length > 0) {
        util.error('Failed to fetch ' + unprocessed.length + ' catalog(s)', 'InternalError');
    }

    const connection = ctx.prev.result || null;
    const campaigns = connection && Array.isArray(connection.campaigns) ? connection.campaigns : [];
    const mapped = attachCatalogs(campaigns, tableData, false);
    if (connection && Array.isArray(connection.campaigns)) {
        return { ...connection, campaigns: mapped };
    }
    return mapped;
}

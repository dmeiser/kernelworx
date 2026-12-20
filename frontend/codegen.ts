import type { CodegenConfig } from '@graphql-codegen/cli';

const config: CodegenConfig = {
  schema: '../tofu/application/schema/schema.graphql',

  documents: ['src/**/*.tsx', 'src/**/*.ts', '!src/types/graphql-generated.ts', '!src/lib/test-*.ts'],

  generates: {
    'src/types/graphql-generated.ts': {
      plugins: ['typescript', 'typescript-operations'],
      config: {
        exactOptionalPropertyTypes: false,

        skipTypename: false,

        enumsAsTypes: true,

        scalars: {
          AWSDateTime: 'string',
          AWSDate: 'string',
          AWSEmail: 'string',
          AWSPhone: 'string',
          AWSURL: 'string',
          AWSJSON: 'Record<string, unknown>',
        },

        typesPrefix: 'Gql',

        addUnderscoreToArgsType: true,

        maybeValue: 'T | null | undefined',

        constEnums: false,
      },
    },
  },

  hooks: {
    afterAllFileWrite: ['prettier --write'],
  },

  ignoreNoDocuments: true,
};

export default config;

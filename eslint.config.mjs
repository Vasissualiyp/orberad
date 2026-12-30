import js from '@eslint/js';
import globals from 'globals';

const noHtmlSinks = [
  'error',
  { object: 'document', property: 'write', message: 'Never write HTML strings.' },
];

export default [
  { ignores: ['node_modules/**', '.venv*/**', 'test-results/**', 'playwright-report/**'] },
  js.configs.recommended,
  {
    files: ['**/*.js', '**/*.mjs'],
    languageOptions: {
      ecmaVersion: 2022,
      sourceType: 'module',
      globals: { ...globals.browser },
    },
    rules: {
      'no-eval': 'error',
      'no-implied-eval': 'error',
      'no-new-func': 'error',
      'no-restricted-properties': noHtmlSinks,
      'no-restricted-syntax': [
        'error',
        {
          selector: 'AssignmentExpression[left.property.name=/^(innerHTML|outerHTML)$/]',
          message:
            'Agent text reaches the DOM as text nodes; server HTML goes through web/static/kernel/html.js only.',
        },
        {
          selector: "CallExpression[callee.property.name='insertAdjacentHTML']",
          message: 'Use web/static/kernel/html.js.',
        },
      ],
      'no-unused-vars': ['error', { argsIgnorePattern: '^_' }],
    },
  },
  {
    files: ['src/agentctl_core/web/static/kernel/html.js'],
    rules: { 'no-restricted-syntax': 'off' },
  },
  {
    files: ['tests/js/**/*.mjs', 'scripts/**/*.mjs'],
    languageOptions: { globals: { ...globals.node } },
  },
  {
    files: ['src/agentctl_core/harness/opencode/plugin/*.js'],
    languageOptions: { globals: { ...globals.node } },
  },
];

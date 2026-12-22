# Receivable AI engineering guide

Prioritize simplicity, financial accuracy, security and maintainability.
Inspect existing work first and preserve files, data and behavior.

## Workflow for every task

1. Understand the business requirement and clarify material ambiguities.
2. Define measurable acceptance criteria before implementation.
3. Plan the smallest useful change. Obtain approval before major architectural changes.
4. Implement incrementally. Avoid unnecessary dependencies and update documentation when behavior changes.
5. Run relevant automated tests, `python -m pytest`, `ruff check .` and `ruff format --check .` in the project environment.
6. Review financial accuracy, security and code quality against the criteria.
7. Fix issues and rerun affected checks. Turn recurring mistakes into automated regression tests.
8. Verify functionality before declaring completion. Report results, unrun checks and limitations. Only claim a pass after a successful run. Explain significant decisions in business terms.

## Guardrails

- Keep data integration, database management, business rules, AI and presentation separate.
- Calculate financial values deterministically in Python or SQL. Use exact monetary units and explicit rounding rules. Verify results against independently worked examples.
- Use AI for contextual interpretation, recommendations and drafting communications. Never rely on AI for calculated amounts.
- Require explicit human approval before each external communication or collection escalation.
- Develop and test with synthetic financial data only. Never expose credentials or API keys in code, commits, logs, prompts or output.

## Version control

- Run relevant tests and quality checks before committing. Commit meaningful changes once verified.
- Review staged files and never commit credentials or sensitive financial information.
- Push to GitHub only after an approved development milestone and explicit approval for the push.
- Keep the repository private. Never make it public without explicit approval.

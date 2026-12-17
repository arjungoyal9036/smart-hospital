# CI/CD pipeline

`ci.yml` (lint, tests, pip-audit, image build + Trivy scan) and `deploy.yml` (deploy to Azure + smoke test, canary and
rollback) are the project's GitHub Actions workflows. They are kept here because the account used to upload the
repository lacked the GitHub `workflow` permission. To activate them:

```bash
gh auth refresh -h github.com -s workflow
git mv ci/github-workflows/*.yml .github/workflows/ && git commit -m "Activate CI/CD workflows" && git push
```

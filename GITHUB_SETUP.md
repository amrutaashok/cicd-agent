# GitHub Setup Guide

This guide walks you through setting up the GitHub repository for the Self-Healing CI/CD Operations Agent.

## Step 1: Create a New Repository on GitHub

1. Go to [github.com/new](https://github.com/new)
2. Fill in the repository details:
   - **Repository name:** `cicd-agent` (or your preferred name)
   - **Description:** `Self-healing CI/CD operations agent - Capstone Project`
   - **Visibility:** Public (or Private if preferred)
   - **Initialize with:** None (we already have a local repo)
3. Click **Create repository**
4. Note the repository URL (you'll need it in Step 2)

## Step 2: Connect Local Repository to GitHub

```bash
cd "c:\Users\awasare\OneDrive - TomTom\2026\AI Training\Capstone_Project_Amruta_personalgit"

# Add remote
git remote add origin https://github.com/YOUR_USERNAME/cicd-agent.git

# Rename branch if needed (GitHub defaults to 'main')
git branch -M main

# Push initial commits
git push -u origin main
```

**If you have multiple remotes or need to change:**

```bash
# View current remotes
git remote -v

# Change origin URL
git remote set-url origin https://github.com/YOUR_USERNAME/cicd-agent.git

# Verify
git remote -v
```

## Step 3: Configure GitHub Secrets (for Workflows)

The GitHub workflows use secrets for API keys. Configure them on GitHub:

1. Go to your repository on GitHub
2. Settings → Secrets and variables → Actions
3. Create the following secrets:

### For Demo Workflow (Optional)

If you want the demo workflow to use a real model:

| Secret | Value | Required |
|---|---|---|
| `ANTHROPIC_API_KEY` | Your Anthropic API key | No (demo uses stub by default) |
| `OPENAI_API_KEY` | Your OpenAI API key | No |
| `AZURE_OPENAI_API_KEY` | Your Azure OpenAI key | No |
| `AZURE_OPENAI_ENDPOINT` | Your Azure endpoint | No |

**Example steps:**

1. Click **New repository secret**
2. Name: `ANTHROPIC_API_KEY`
3. Value: Paste your key (from https://console.anthropic.com)
4. Click **Add secret**

### For Release Workflow (Optional)

If you want to publish to PyPI:

| Secret | Value | Required |
|---|---|---|
| `PYPI_API_TOKEN` | Your PyPI API token | No |

## Step 4: Verify Workflows

1. Push a test commit:

```bash
echo "# Test commit" >> GITHUB_SETUP.md
git add GITHUB_SETUP.md
git commit -m "test: verify GitHub workflows"
git push origin main
```

2. Go to your repository on GitHub
3. Click **Actions**
4. You should see the CI workflow running
5. Wait for it to complete (should take 2-5 minutes)
6. Click on the workflow to see details

## Step 5: Enable GitHub Pages (Optional)

To host documentation:

1. Settings → Pages
2. Source: Deploy from a branch
3. Branch: `main`, folder: `/docs`
4. Click **Save**

Documentation will be available at: `https://YOUR_USERNAME.github.io/cicd-agent/`

## Step 6: Configure Branch Protection (Recommended)

To protect the main branch:

1. Settings → Branches
2. Click **Add rule**
3. Branch name pattern: `main`
4. Enable:
   - ✅ Require a pull request before merging
   - ✅ Require status checks to pass before merging
   - Select: Tests, CI, Security
   - ✅ Include administrators
5. Click **Create**

## Step 7: Set Up Code Owners (Optional)

Create `.github/CODEOWNERS`:

```
# Catch-all
* @amruta-wasare

# Architecture decisions
docs/ @amruta-wasare
runbook.yaml @amruta-wasare

# Specific components
src/cicd_agent/guardrails/ @amruta-wasare
```

## Step 8: Configure Issue Labels (Optional)

Go to Issues → Labels and create:

```
bug (red)
enhancement (green)
documentation (blue)
wontfix (gray)
good first issue (light green)
help wanted (light blue)
```

## Step 9: Create Release

When ready to release:

```bash
# Tag the release
git tag -a v0.1.0 -m "Release v0.1.0 - Initial release"

# Push tag
git push origin v0.1.0
```

This triggers the release workflow automatically.

## Step 10: Enable Required Status Checks

1. Settings → Status checks
2. Require branches to be up to date before merging: ✅
3. Select the following checks as required:
   - CI
   - Tests
   - Security

## Troubleshooting

### Workflows Not Running

**Issue:** Workflow files exist but workflows don't appear in Actions tab.

**Solution:**
```bash
# Ensure workflows are committed and pushed
git add .github/workflows/
git commit -m "Add workflows"
git push origin main

# Wait 1-2 minutes for GitHub to detect them
```

### Authentication Errors

**Issue:** `fatal: Authentication failed` when pushing.

**Solution:**

1. Use a Personal Access Token (PAT):
   - Go to Settings → Developer settings → Personal access tokens
   - Create token with `repo` scope
   - Use token as password when pushing

2. Or set up SSH:
   ```bash
   # Generate SSH key
   ssh-keygen -t ed25519 -C "your_email@example.com"
   
   # Add to GitHub
   # Settings → SSH and GPG keys → New SSH key
   
   # Use SSH URL for remote
   git remote set-url origin git@github.com:YOUR_USERNAME/cicd-agent.git
   ```

### Workflow Secrets Not Working

**Issue:** Workflow fails with "secret is not defined".

**Solution:**

1. Verify secret is created: Settings → Secrets and variables → Actions
2. Verify secret name matches exactly (case-sensitive)
3. Try adding a simple secret and use it to test:

```yaml
- name: Test secret
  run: |
    if [ -z "${{ secrets.TEST_SECRET }}" ]; then
      echo "Secret not found"
    else
      echo "Secret is set"
    fi
```

### Push Rejected: Branch Protected

**Issue:** `refusing to allow pushing a commit that creates annotated tag`

**Solution:**

```bash
# Use lightweight tag instead of annotated
git tag v0.1.0  # (no -a flag)
git push origin v0.1.0
```

## Next Steps

1. ✅ Local repository initialized
2. ✅ GitHub repository created
3. ✅ Remote configured
4. ✅ Workflows verified
5. Create your first feature branch:

```bash
git checkout -b feature/add-gitlab-adapter
# Make changes...
git add src/cicd_agent/adapters/gitlab_ci.py
git commit -m "feat: add GitLab CI adapter"
git push origin feature/add-gitlab-adapter
```

6. Create a Pull Request on GitHub
7. Wait for CI pipeline to pass
8. Request review
9. Merge when approved

## References

- [GitHub Documentation](https://docs.github.com)
- [GitHub Actions Documentation](https://docs.github.com/en/actions)
- [Creating & Managing Personal Access Tokens](https://docs.github.com/en/authentication/keeping-your-account-and-data-secure/managing-your-personal-access-tokens)
- [SSH Key Setup](https://docs.github.com/en/authentication/connecting-to-github-with-ssh)

---

**Questions?** See [.github/CONTRIBUTING.md](.github/CONTRIBUTING.md) or open a discussion on GitHub.

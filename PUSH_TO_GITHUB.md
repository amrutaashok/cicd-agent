# Quick Start: Push to GitHub

This file provides a quick reference for pushing your project to GitHub.

## Prerequisites

✅ Local repository initialized  
✅ All files committed  
✅ GitHub account ready

## Step 1: Create GitHub Repository (5 minutes)

1. Go to https://github.com/new
2. Fill in details:
   - **Repository name:** `cicd-agent` (or your preferred name)
   - **Description:** `Self-healing CI/CD operations agent - Capstone Project`
   - **Visibility:** Public (recommended for open-source)
   - **Initialize with:** None (leave unchecked—we have local history)
3. Click **Create repository**
4. **Copy the HTTPS URL** shown after creation (e.g., `https://github.com/YOUR_USERNAME/cicd-agent.git`)

## Step 2: Connect Local Repository to GitHub (1 minute)

```powershell
# Navigate to project directory
cd "c:\Users\awasare\OneDrive - TomTom\2026\AI Training\Capstone_Project_Amruta_personalgit"

# Add GitHub as remote (replace with your URL)
git remote add origin https://github.com/YOUR_USERNAME/cicd-agent.git

# Verify remote was added
git remote -v
# Output should show:
# origin  https://github.com/YOUR_USERNAME/cicd-agent.git (fetch)
# origin  https://github.com/YOUR_USERNAME/cicd-agent.git (push)
```

## Step 3: Rename Branch to Main (Optional, if on "master")

```powershell
# Check current branch
git branch

# If on "master", rename to "main" (GitHub default)
git branch -M main

# Verify
git branch
```

## Step 4: Push to GitHub (1-2 minutes)

```powershell
# Push all commits with upstream tracking
git push -u origin main

# This will:
# - Push 4 commits (Initial, docs, README, setup guide)
# - Create main branch on GitHub
# - Set up tracking relationship
```

**You'll be prompted for authentication:**
- **Option A: Personal Access Token (Recommended)**
  - Username: `YOUR_USERNAME`
  - Password: Paste your GitHub Personal Access Token
  - Generate token: https://github.com/settings/tokens
  
- **Option B: SSH Key**
  - Set up SSH key: https://docs.github.com/en/authentication/connecting-to-github-with-ssh

## Step 5: Verify Push Succeeded

Go to `https://github.com/YOUR_USERNAME/cicd-agent`

You should see:
- ✅ 4 commits in the main branch
- ✅ All files visible in the file browser
- ✅ README.md displayed on the repository homepage
- ✅ Green checkmark next to recent commits (workflows running)

## Step 6: Watch Workflows Run (3-5 minutes)

1. Click the **Actions** tab on your repository
2. You should see the CI workflow running
3. Wait for it to complete (should show ✅ green checkmark)

**If workflows don't appear:**
- Wait 1-2 minutes for GitHub to detect `.github/workflows/`
- Refresh the page
- Check commit message shows workflows were committed

## Step 7: Configure GitHub (Optional but Recommended)

### Add Secrets (for Real Model Demos)

1. Go to Settings → Secrets and variables → Actions
2. Click **New repository secret**
3. Add (optional):
   - `ANTHROPIC_API_KEY`: Your Anthropic key
   - `OPENAI_API_KEY`: Your OpenAI key

### Enable Branch Protection

1. Go to Settings → Branches
2. Click **Add rule**
3. Branch name pattern: `main`
4. Enable:
   - ✅ Require a pull request before merging
   - ✅ Require status checks to pass
   - ✅ Require branches to be up to date
5. Click **Create**

## Done! 🎉

Your project is now on GitHub with:

✅ All source code  
✅ Full documentation  
✅ GitHub Actions workflows (auto-running)  
✅ Issue templates  
✅ Contributing guide  
✅ Ready for collaboration

## Next Steps

1. **Share the repository link** with evaluators: `https://github.com/YOUR_USERNAME/cicd-agent`
2. **Create your first feature branch:** `git checkout -b feature/my-feature`
3. **Push feature for review:** `git push origin feature/my-feature`
4. **Create a Pull Request** on GitHub
5. **Invite reviewers** and merge when approved

## Troubleshooting

### "fatal: Authentication failed"

**Solution:**
```powershell
# Use Personal Access Token instead of password
# 1. Go to https://github.com/settings/tokens
# 2. Create token with 'repo' scope
# 3. Try pushing again, use token as password
```

### "Permission denied (publickey)"

**Solution:**
```powershell
# You're using SSH but don't have SSH key set up
# Option A: Use HTTPS instead
git remote set-url origin https://github.com/YOUR_USERNAME/cicd-agent.git

# Option B: Set up SSH key
# See: https://docs.github.com/en/authentication/connecting-to-github-with-ssh
```

### Workflows Not Running

**Solution:**
```powershell
# Verify workflows are committed
git status
# Should show "nothing to commit"

# If not, commit them first:
git add .github/workflows/
git commit -m "Add GitHub workflows"
git push origin main

# Wait 2 minutes for GitHub to detect
```

### "Refused to allow pushing annotated tag"

**Use lightweight tags:**
```powershell
git tag v0.1.0  # (no -a flag)
git push origin v0.1.0
```

## Commands Quick Reference

```powershell
# Check status
git status

# View commits
git log --oneline

# View remotes
git remote -v

# Push to GitHub
git push origin main

# Create feature branch
git checkout -b feature/name

# Push feature branch
git push -u origin feature/name

# Pull latest
git pull origin main
```

## Documentation Files

| File | Purpose | Read Time |
|---|---|---|
| `README.md` | Project overview | 5 min |
| `GITHUB_SETUP.md` | Detailed GitHub setup | 10 min |
| `docs/design.md` | High-level design | 20 min |
| `docs/ARCHITECTURE.md` | Deep dive architecture | 30 min |
| `docs/IMPLEMENTATION.md` | API reference | 45 min |
| `.github/CONTRIBUTING.md` | Development guide | 15 min |

## Support

- **Questions?** Check `.github/CONTRIBUTING.md`
- **GitHub help:** https://docs.github.com
- **Git help:** https://git-scm.com/doc

---

**You're all set! Your Capstone project is ready for evaluation on GitHub. 🚀**

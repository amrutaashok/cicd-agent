# Quick Start: Push to GitHub

This file provides a quick reference for pushing your project to GitHub at **https://github.com/amrutaashok/cicd-agent**

## Prerequisites

✅ Local repository initialized  
✅ All files committed  
✅ GitHub account ready  
✅ **Create the repository at https://github.com/new first**

## Step 1: Create GitHub Repository (2 minutes)

1. Go to https://github.com/new
2. Fill in details:
   - **Repository name:** `cicd-agent`
   - **Description:** `Self-healing CI/CD operations agent - Capstone Project`
   - **Visibility:** Public
   - **Initialize with:** None (leave unchecked—we have local history)
3. Click **Create repository**
4. You'll see confirmation. The URL is: `https://github.com/amrutaashok/cicd-agent.git`

## Step 2: Connect Local Repository to GitHub (1 minute)

```powershell
cd "c:\Users\awasare\OneDrive - TomTom\2026\AI Training\Capstone_Project_Amruta_personalgit"

# Add GitHub as remote (your personal account)
git remote add origin https://github.com/amrutaashok/cicd-agent.git

# Verify remote was added
git remote -v
```

**Note:** If you already have an origin remote:
```powershell
git remote set-url origin https://github.com/amrutaashok/cicd-agent.git
```

## Step 3: Rename Branch to Main (Optional)

```powershell
git branch -M main
git branch
```

## Step 4: Push to GitHub (1-2 minutes)

```powershell
git push -u origin main
```

**You'll be prompted for authentication:**
- **Username:** `amrutaashok`
- **Password:** Your GitHub Personal Access Token
  - Generate at: https://github.com/settings/tokens (with 'repo' scope)

## Step 5: Verify Push Succeeded

Go to: **https://github.com/amrutaashok/cicd-agent**

You should see:
- ✅ 5 commits in main branch
- ✅ All 74 files
- ✅ README.md on homepage
- ✅ Green checkmarks next to commits

## Step 6: Watch Workflows Run (3-5 minutes)

1. Click **Actions** tab
2. CI workflow should be running
3. Wait for ✅ green checkmark

## Step 7: Configure GitHub (Optional)

**Add Secrets (for real model demos):**
1. Settings → Secrets and variables → Actions
2. Create:
   - `ANTHROPIC_API_KEY`: Your key
   - `OPENAI_API_KEY`: Your key

**Enable Branch Protection:**
1. Settings → Branches
2. Add rule for `main`
3. Enable:
   - Require pull request before merging
   - Require status checks to pass
   - Require branches up to date

## Done! 🎉

Your project is now on GitHub at: **https://github.com/amrutaashok/cicd-agent**

Share this link with evaluators! All workflows will run automatically.

## Troubleshooting

| Problem | Solution |
|---------|----------|
| "Authentication failed" | Use Personal Access Token (not password) |
| "Permission denied (publickey)" | Use HTTPS instead of SSH |
| "Workflows not running" | Wait 2 min, refresh Actions tab |
| "Repository not found" | Create repo at https://github.com/new first |

## Commands Quick Reference

```powershell
# Check status
git status

# View commits
git log --oneline

# View remotes
git remote -v

# Push to GitHub
git push -u origin main

# Create feature branch
git checkout -b feature/name

# Push feature branch
git push -u origin feature/name
```

---

**Next: Create the repository on GitHub, then run `git push -u origin main`**

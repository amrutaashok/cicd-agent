# Create Repository on GitHub

Your account: **https://github.com/amrutaashok**

## Step 1: Create the Repository

1. Go to: **https://github.com/new**

2. Fill in these details:
   ```
   Repository name:        cicd-agent
   Description:            Self-healing CI/CD operations agent - Capstone Project
   Visibility:             Public
   Initialize with:        (leave unchecked - NO README, NO .gitignore, NO license)
   ```

3. Click **Create repository**

4. You'll see a page with instructions. It should show something like:
   ```
   git branch -M main
   git push -u origin main
   ```

## Step 2: Push from Your Computer

Once the repository is created, run this command in PowerShell:

```powershell
cd "c:\Users\awasare\OneDrive - TomTom\2026\AI Training\Capstone_Project_Amruta_personalgit"

git push -u origin main
```

You'll be prompted for authentication:
- **Username:** amrutaashok
- **Password:** Your GitHub Personal Access Token

(If you don't have a PAT, generate one at: https://github.com/settings/tokens)

## Step 3: Verify

Your repository will be at:
**https://github.com/amrutaashok/cicd-agent**

You should see:
- ✅ All files pushed
- ✅ 5 commits visible
- ✅ Code visible in the file browser
- ✅ Workflows running in Actions tab (after 2 minutes)

---

**Let me know once the repository is created, and we'll push your code!**

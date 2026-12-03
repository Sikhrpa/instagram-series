# SikhRPA Firearm Basics Video Reels — Setup & Workflow Guide

Automated monthly generation of **10–15 second photorealistic vertical (`9:16`) Firearm Basics Instagram Reels** featuring SikhRPA's recurring Sikh characters (**Instructor Harpreet Singh** and **Student Simran Kaur**), powered by **Google Gemini Omni 1.2 Flash (`gemini-omni-1.2-flash`)** and locked reference portraits in [`assets/characters/`](assets/characters/).

---

## Cost & Credit Efficiency
- **0 Antigravity credits** once set up — runs entirely inside GitHub Actions.
- **Estimated Google Gemini API cost:** ~\$0.07/sec at `720p` → **~\$0.85 per 12s Reel** → **~\$3.40–\$5.00/month** for a monthly batch of 4 Reels (1/week).
- Every generated episode saves its `interaction_id` in `video_generation_state.json`, enabling cheap **multi-turn conversational edits** if a clip ever needs a minor tweak instead of regenerating from scratch.

---

## 5-Minute Setup

### 1. Add `GEMINI_API_KEY` to GitHub Secrets
1. Open [Google AI Studio](https://aistudio.google.com/apikey) on a Google Cloud / AI Studio account with **Paid Tier billing** enabled (video generation requires Paid Tier).
2. Create an API key.
3. In your GitHub repository (`Sikhrpa/instagram-series`), go to:
   **Settings → Secrets and variables → Actions → New repository secret**
   - **Name:** `GEMINI_API_KEY`
   - **Secret:** *(paste your Google AI Studio key)*

### 2. Enable GitHub Actions to Open Pull Requests
1. In GitHub, go to **Settings → Actions → General → Workflow permissions**.
2. Check **"Allow GitHub Actions to create and approve pull requests"** and click **Save**.

### 3. Run Your First 1-Episode Test (`reel-01`)
1. Go to **Actions → Generate Monthly SikhRPA Firearm Basics Reels → Run workflow**.
2. Keep the defaults:
   - `mode`: `single_episode`
   - `episode_id`: `reel-01`
   - `resolution`: `720p`
3. Click **Run workflow**.
4. In ~2–4 minutes, GitHub Actions will:
   - Generate `reel-01` with Instructor Harpreet Singh (`12s`, `9:16`, native spoken audio)
   - Composite crisp **English + Gurmukhi** caption overlays, SikhRPA crest pill, 9:16 cover JPEG, and a 1.8s `sikhrpa.org` end card
   - Open a **Pull Request** with a Safety Review Checklist + downloadable MP4 artifact.

### 4. Review & Merge (Human Safety Gate)
- **Nothing ever auto-posts to Instagram without your approval.**
- Watch the MP4 from the PR or the workflow's **Artifacts** tab.
- Check muzzle/trigger discipline, dastar/attire naturalness, audio clarity, and Gurmukhi text.
- If it looks great → **Merge the Pull Request**. Your existing [`auto-post-instagram.yml`](.github/workflows/auto-post-instagram.yml) will automatically publish each Reel on its scheduled Friday slot!

---

## Monthly Automation Schedule
On the **1st of every month at 9:00 AM PST**, `.github/workflows/generate-monthly-reels.yml` automatically generates the **next 4 pending episodes** from [`scripts/video_episodes.json`](scripts/video_episodes.json) into a single Pull Request so you can review a full month's Reels in ~2 minutes.

---

## Refining a Clip (Conversational Edit)
If a clip has a tiny flaw (lighting, expression, framing), you don't have to regenerate from scratch:
1. Go to **Actions → Generate Monthly SikhRPA Firearm Basics Reels → Run workflow**.
2. Set:
   - `mode`: `edit_episode`
   - `episode_id`: e.g. `reel-01`
   - `edit_prompt`: e.g. `"Brighten the classroom daylight and keep both hands flat on the table"`
3. It reuses the saved `interaction_id` from `video_generation_state.json` and opens a new review PR.

---

## Adding More Episodes
The starter queue in [`scripts/video_episodes.json`](scripts/video_episodes.json) includes **12 episodes (3 full months: Jan–Mar 2027)**:
- **Batch 1 (Jan 2027):** The 4 Universal Firearm Safety Rules (`reel-01` – `reel-04`)
- **Batch 2 (Feb 2027):** Dastar Hearing Protection, ANSI Z87.1 Eye Pro, Chamber Flags, CA Safe Storage PC § 25100 (`reel-05` – `reel-08`)
- **Batch 3 (Mar 2027):** CA Locked-Container Transport, Free CA FSC Practice Exam, Range Cease-Fire Etiquette, Range IFAK / Stop the Bleed (`reel-09` – `reel-12`)

To queue April 2027 and beyond, simply append new entries to `episodes` in [`scripts/video_episodes.json`](scripts/video_episodes.json) and validate locally anytime with:
```bash
python3 scripts/generate_video_reels.py --batch-next 4 --dry-run
```

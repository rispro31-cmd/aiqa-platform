# Sharing AIQA as a link

A `localhost` link only opens on the computer that is running the app. To give an interviewer a link
they can open in their own browser, use option 1 (permanent, free) or option 2 (temporary, 2 minutes).

## Option 1: Permanent free link on Hugging Face Spaces (recommended)

You get a link like `https://huggingface.co/spaces/<your-name>/aiqa` that works any time, with no laptop running.

1. Create a free account at https://huggingface.co (sign up, confirm email).
2. Click your profile picture → **New Space**.
3. Space name: `aiqa`. License: MIT. **Space SDK: Docker** → template **Blank**. Hardware: **CPU basic (free)**. Visibility: **Public**. Click **Create Space**.
4. On the new Space page open **Files** → **Add file** → **Upload files**.
5. Unzip `AIQA-platform.zip`, open the `aiqa` folder, select **everything inside it**
   (`Dockerfile`, `README.md`, `requirements.txt`, the `qa_platform` and `demo_project` folders, and the rest)
   and drag it into the upload box. Click **Commit changes to main**.
6. Wait 3 to 5 minutes while it builds (the Space shows "Building", then "Running").
7. Share the Space link. The app appears with a **Run the live demo** button.

Notes
- `README.md` starts with a small settings block (`sdk: docker`, `app_port: 7860`) that Hugging Face reads. Keep it.
- Free Spaces go to sleep after about 2 days with no visitors and wake up when someone opens the link
  (takes about a minute). Open the link yourself shortly before the interview.
- For a cleaner link, the "direct URL" is shown under the Space's **⋮ menu → Embed this Space**
  (looks like `https://<your-name>-aiqa.hf.space`).

### Alternative: Render (also free)
Push the `aiqa` folder to a GitHub repository, then at https://render.com choose **New → Blueprint**,
pick the repository, and Render reads `render.yaml`. The free plan sleeps after 15 minutes idle and wakes
in about a minute on the next visit.

## Option 2: Temporary link from your own laptop (fastest)

Good for a live interview call. The link works only while the laptop is on and the window is open.

1. Install cloudflared once:
   - Mac: `brew install cloudflared`
   - Windows: `winget install --id Cloudflare.cloudflared`
   - Linux/WSL: download from https://developers.cloudflare.com/cloudflare-one/connections/connect-networks/downloads/
2. In the `aiqa` folder run `./share_link.sh` (Mac/Linux/WSL).
   On Windows: double-click `start_windows.bat`, then in a second window run
   `cloudflared tunnel --url http://localhost:8000`.
3. Copy the `https://something.trycloudflare.com` address it prints and send it.

## Option 3: Only on your own computer

- Mac/Linux/WSL: `./start.sh` → opens http://localhost:8000
- Windows: double-click `start_windows.bat`

## Safety when the link is public

Hosted copies run in **public mode** (`AIQA_PUBLIC=1`, set automatically by the Dockerfile and
`share_link.sh`):

- The bundled demo runs the full loop: tests, fixes and verification in the sandbox.
- Projects uploaded by visitors are analysed **statically only**: their code is never executed.
  Set `AIQA_ALLOW_UPLOAD_EXEC=1` to change this, only on a host you are happy to expose.
- Uploads are limited to 20 MB (`AIQA_MAX_UPLOAD_MB`), Git links to public GitHub, GitLab or Bitbucket,
  and runs are processed one at a time.

This is also a good point to explain in an interview: the system must not execute untrusted code
without isolation and permission controls, so public mode keeps that rule even for anonymous visitors.

## Adding Claude (optional)

On Hugging Face: Space **Settings → Variables and secrets → New secret**, name `ANTHROPIC_API_KEY`.
Restart the Space. The AI review, AI-written tests and AI rewrites of broken functions switch on automatically.
Keep the key a secret, never put it in a file.

# Google sign-in

Users can sign in with Google next to email and password. It is off until the API has a
Google OAuth client id: with `GOOGLE_CLIENT_ID` empty, the sign-in page shows no Google
button and `POST /auth/google` answers 404.

## How it works

1. The sign-in page asks the API which methods it offers (`GET /auth/config`). With a client
   id, it loads Google Identity Services (`https://accounts.google.com/gsi/client`) and shows
   Google's "Sign in with Google" button.
2. Google returns a signed **ID token** to the browser, which sends it to `POST /auth/google`.
3. The API checks the token (`apps/api/app/services/google_auth.py`): the RS256 signature
   against Google's published keys, the audience (our client id), the issuer, the expiry,
   and that Google verified the email address. No client secret is used: this is the
   ID-token flow, not the OAuth code flow, and the app never sees the user's Google password
   or any Google data other than the name and email in the token.
4. The API signs the user in with its own access and refresh tokens, exactly as after an
   email sign-in.

Accounts:

- **A new Google user** must accept the data notice first, as with email sign-up: on
  "Create an account", tick the notice, then continue with Google. Signing in with Google
  from the "Sign in" tab with no account yet shows a message saying so.
- **An existing email/password account with the same address** is signed in, not
  duplicated: Google has verified that the person owns the address.
- An account created with Google has no password; it signs in with Google only.

## Setting it up

1. Open the Google Cloud console (https://console.cloud.google.com/), create or pick a
   project, and open **APIs & Services → OAuth consent screen**. Choose **External**, enter
   the app name, a support email and the developer contact email, and add the scopes
   `openid`, `email` and `profile`. While the app is in "Testing", only the test users you
   list can sign in; publish it to allow anyone with a Google account.
2. Open **APIs & Services → Credentials → Create credentials → OAuth client ID** and choose
   **Web application**.
3. Under **Authorised JavaScript origins**, add every address the web app is opened from,
   with no path and no trailing slash:
   - `http://localhost:3000` (and `http://127.0.0.1:3000` if you use it) for local runs;
   - the public web address of a deployment, for example `https://interview-web.onrender.com`.
   No redirect URI is needed (the button uses a popup).
4. Copy the **Client ID** (it ends in `.apps.googleusercontent.com`) into the API's `.env`:

   ```
   GOOGLE_CLIENT_ID=1234567890-abc123.apps.googleusercontent.com
   ```

   The client id is public (it is sent to every browser); there is no secret to store.
5. Restart the API. The web app needs no rebuild: it reads the client id from the API.

## Checking it

- `GET /auth/config` returns `{"google_client_id": "<your id>"}`.
- The sign-in page shows the Google button under the email form; on "Create an account" it
  appears once the data notice is ticked.
- If the button shows "origin not allowed", the address in the browser is missing from the
  authorised JavaScript origins (step 3). Changes there can take a few minutes to apply.

## Tests

`tests/test_google_signin.py` signs ID tokens with a test RSA key and checks: a valid token,
a wrong signature, audience, issuer, expiry and unverified email are refused; the endpoint is
404 without a client id; a new user needs consent; the second sign-in reuses the account; an
email/password account with the same address is linked; a Google-only account has no password.
No request goes to Google.

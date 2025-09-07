import os
from google_auth_oauthlib.flow import InstalledAppFlow

# Scope: upload/manage YouTube videos
SCOPES = ["https://www.googleapis.com/auth/youtube.upload"]

# Use Render's persistent disk
DATA_DIR = "/var/data/storybot"
os.makedirs(DATA_DIR, exist_ok=True)

TOKEN_FILE = os.path.join(DATA_DIR, "youtube_token.json")
CREDENTIALS_FILE = "credentials.json"  # stays in Render secret files


def authorize_manually():
    if os.path.exists(TOKEN_FILE):
        print("✅ SUCCESS: youtube_token.json already exists. You are authorized.")
        return

    print("\n--- Starting YouTube Authorization Process ---")

    if not os.path.exists(CREDENTIALS_FILE):
        print("\n❌ ERROR: The 'credentials.json' file was not found.")
        print("Please upload it to Render as a Secret File.")
        return

    flow = InstalledAppFlow.from_client_secrets_file(CREDENTIALS_FILE, SCOPES)

    auth_url, _ = flow.authorization_url(prompt="consent")

    print("\nStep 1: Please visit this URL to authorize this application:")
    print(f"\n{auth_url}\n")

    print("After you authorize, you will be redirected to a localhost URL.")
    print("Copy the entire `code` parameter from the address bar (between &code= and &scope=).")

    code = input("\nStep 2: Paste the authorization code here:\n> ")

    try:
        flow.fetch_token(code=code)
        creds = flow.credentials

        with open(TOKEN_FILE, "w") as token:
            token.write(creds.to_json())

        print("\n========================================================")
        print("✅ SUCCESS! youtube_token.json has been created in persistent storage.")
        print("You now have permission to upload videos via YouTube API.")
        print("========================================================")

    except Exception as e:
        print(f"\n❌ ERROR: An error occurred: {e}")


if __name__ == "__main__":
    authorize_manually()

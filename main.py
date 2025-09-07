import os
import json
import random
import requests
import google.generativeai as genai
from flask import Flask, jsonify
from moviepy.editor import (ImageClip, AudioFileClip, VideoFileClip,
                            concatenate_videoclips, TextClip,
                            CompositeVideoClip, CompositeAudioClip, vfx)
from moviepy.audio.fx.all import audio_loop
from google.oauth2.credentials import Credentials
from googleapiclient.discovery import build
from googleapiclient.http import MediaFileUpload


# --- CONFIGURATION ---
GEMINI_API_KEY = os.environ.get("GEMINI_API_KEY")
CLIPDROP_API_KEY = os.environ.get("CLIPDROP_API_KEY")
ELEVENLABS_API_KEY = os.environ.get("ELEVENLABS_API_KEY")

YOUTUBE_SCOPES = ["https://www.googleapis.com/auth/youtube.upload"]

# Persistent storage on Render
DATA_DIR = "/var/data/storybot"
ASSETS_DIR = os.path.join(DATA_DIR, "assets")
INTRO_FOLDER = os.path.join(DATA_DIR, "intros")
OUTRO_FOLDER = os.path.join(DATA_DIR, "outros")
MUSIC_FOLDER = os.path.join(DATA_DIR, "music")

os.makedirs(ASSETS_DIR, exist_ok=True)
os.makedirs(INTRO_FOLDER, exist_ok=True)
os.makedirs(OUTRO_FOLDER, exist_ok=True)
os.makedirs(MUSIC_FOLDER, exist_ok=True)

# File paths
STORY_PROMPTS_FILE = os.path.join(DATA_DIR, "story_prompts.txt")
YOUTUBE_TOKEN_FILE = os.path.join(DATA_DIR, "youtube_token.json")
CREDENTIALS_FILE = "credentials.json"  # stored as secret file

NUM_SCENES = 6


# --- HELPERS ---
def get_random_file(folder):
    if not os.path.exists(folder):
        return None
    files = [
        os.path.join(folder, f) for f in os.listdir(folder)
        if not f.startswith(".")
    ]
    return random.choice(files) if files else None


def download_file(url, path):
    r = requests.get(url, stream=True)
    with open(path, "wb") as f:
        for chunk in r.iter_content(1024):
            f.write(chunk)


# --- STORY PROMPTS ---
def get_story_prompt():
    if not os.path.exists(STORY_PROMPTS_FILE):
        open(STORY_PROMPTS_FILE, "w").close()

    with open(STORY_PROMPTS_FILE, "r+", encoding="utf-8") as f:
        lines = [line.strip() for line in f if line.strip()]

        if not lines:  # refill with 10 prompts
            print("⚡ No prompts found. Generating 10 fresh prompts...")
            genai.configure(api_key=GEMINI_API_KEY)
            model = genai.GenerativeModel("gemini-1.5-flash")
            prompt = """Generate 10 unique children's story themes.
            Keep them short (5-7 words each), imaginative, and kid-friendly.
            Return them as a JSON array of strings."""
            response = model.generate_content(prompt)
            prompts = json.loads(response.text.strip().replace("```json",
                                                               "").replace(
                                                                   "```", ""))
            with open(STORY_PROMPTS_FILE, "w", encoding="utf-8") as fw:
                fw.writelines([s + "\n" for s in prompts])
            return prompts[0]

        # take first prompt & rotate
        prompt = lines[0]
        f.seek(0)
        f.truncate()
        f.writelines([line + "\n" for line in lines[1:]])
        return prompt


# --- STORY + ART ---
def generate_story_and_art(story_prompt):
    print("🎨 Generating story + art prompts...")
    genai.configure(api_key=GEMINI_API_KEY)
    model = genai.GenerativeModel("gemini-1.5-flash")
    req = f"""
    You are a children's author.
    Create a story for theme "{story_prompt}".
    Return JSON with:
    "story_script": {NUM_SCENES} short paragraphs,
    "image_prompts": {NUM_SCENES} illustration prompts (watercolor style).
    """
    resp = model.generate_content(req)
    return json.loads(resp.text.strip().replace("```json",
                                                "").replace("```", ""))


# --- IMAGE GEN ---
def generate_images(prompts):
    paths = []
    for i, p in enumerate(prompts):
        print(f"🖼 Generating image {i+1}...")
        api_url = "https://api.clipdrop.co/text-to-image/v1"
        headers = {"x-api-key": CLIPDROP_API_KEY}
        files = {"prompt": (None, p)}
        r = requests.post(api_url, headers=headers, files=files)
        out = os.path.join(ASSETS_DIR, f"scene_{i+1}.png")
        with open(out, "wb") as f:
            f.write(r.content)
        paths.append(out)
    return paths


# --- AUDIO (ElevenLabs) ---
def generate_audio(script):
    paths = []
    for i, text in enumerate(script):
        print(f"🎤 Generating narration {i+1}...")
        url = "https://api.elevenlabs.io/v1/text-to-speech/exAVe5bpxUBsYwX6aJ6N"  # default voice
        headers = {
            "xi-api-key": ELEVENLABS_API_KEY,
            "Content-Type": "application/json"
        }
        data = {
            "text": text,
            "voice_settings": {
                "stability": 0.7,
                "similarity_boost": 0.7
            }
        }
        r = requests.post(url, headers=headers, json=data)
        out = os.path.join(ASSETS_DIR, f"scene_{i+1}.mp3")
        with open(out, "wb") as f:
            f.write(r.content)
        paths.append(out)
    return paths


# --- VIDEO ASSEMBLY ---
def assemble_video(intro, images, audios, script, outro):
    print("🎬 Assembling video...")
    clips = []

    # intro clip
    if intro:
        intro_clip = VideoFileClip(intro)
        clips.append(intro_clip.subclip(0, min(5, intro_clip.duration)))

    # pick random music
    music_file = get_random_file(MUSIC_FOLDER)
    music = AudioFileClip(music_file) if music_file else None

    for i, (img, audio, text) in enumerate(zip(images, audios, script)):
        audio_clip = AudioFileClip(audio)
        img_clip = ImageClip(img).set_duration(
            audio_clip.duration).resize(height=720)

        # subtle pan/zoom
        img_clip = img_clip.fx(vfx.resize, width=1280).set_position("center")

        # subtitles
        txt_clip = TextClip(
            txt=text,
            fontsize=32,
            color="white",
            font="Arial-Bold",
            stroke_color="black",
            stroke_width=2,
            size=(1200, None),
            method="caption",
        ).set_duration(audio_clip.duration).set_position(("center", "bottom"))

        # narration
        scene_audio = audio_clip

        # add bg music quietly
        if music:
            bg = audio_loop(music, duration=scene_audio.duration).volumex(0.15)
            scene_audio = CompositeAudioClip([scene_audio, bg])

        scene = CompositeVideoClip([img_clip, txt_clip]).set_audio(scene_audio)
        clips.append(scene)

    # outro clip
    if outro:
        outro_clip = VideoFileClip(outro)
        clips.append(outro_clip.subclip(0, min(5, outro_clip.duration)))

    final = concatenate_videoclips(clips, method="compose")
    out_path = os.path.join(DATA_DIR, "final_story.mp4")
    final.write_videofile(out_path, fps=24)
    return out_path


# --- THUMBNAIL GEN ---
def generate_thumbnail(story_prompt):
    print("🖼 Generating thumbnail...")
    genai.configure(api_key=GEMINI_API_KEY)
    model = genai.GenerativeModel("gemini-1.5-flash")

    thumb_prompt = f"""
    Create a short, colorful illustration prompt for a children's story video thumbnail.
    Theme: "{story_prompt}".
    Style: bright, playful, cartoonish, kid-friendly, very eye-catching.
    Focus: main character or magical element, minimal text, 1280x720 composition.
    """

    resp = model.generate_content(thumb_prompt)
    clean_prompt = resp.text.strip().replace("```json", "").replace("```", "").strip()

    api_url = "https://api.clipdrop.co/text-to-image/v1"
    headers = {"x-api-key": CLIPDROP_API_KEY}
    files = {"prompt": (None, clean_prompt)}
    r = requests.post(api_url, headers=headers, files=files)

    out = os.path.join(ASSETS_DIR, "thumbnail.png")
    with open(out, "wb") as f:
        f.write(r.content)
    return out


# --- YOUTUBE UPLOAD ---
def upload_to_youtube(video, story_prompt):
    print("📤 Uploading to YouTube (private for review)...")
    genai.configure(api_key=GEMINI_API_KEY)
    model = genai.GenerativeModel("gemini-1.5-flash")
    meta_prompt = f"""
    Generate YouTube metadata for a kids story: "{story_prompt}".
    JSON with: "title", "description", "tags".
    """
    resp = model.generate_content(meta_prompt)
    meta = json.loads(resp.text.strip().replace("```json",
                                                "").replace("```", ""))

    creds = Credentials.from_authorized_user_file(YOUTUBE_TOKEN_FILE,
                                                  YOUTUBE_SCOPES)
    youtube = build("youtube", "v3", credentials=creds)

    # Generate thumbnail
    thumbnail_path = generate_thumbnail(story_prompt)

    body = {
        "snippet": {
            "title": meta["title"],
            "description": meta["description"],
            "tags": meta["tags"],
            "categoryId": "27",  # Education
        },
        "status": {
            "privacyStatus": "private"
        },
    }

    request = youtube.videos().insert(
        part=",".join(body.keys()),
        body=body,
        media_body=MediaFileUpload(video, chunksize=-1, resumable=True),
    )
    response = request.execute()

    youtube.thumbnails().set(
        videoId=response["id"],
        media_body=MediaFileUpload(thumbnail_path)).execute()

    print(
        f"✅ Uploaded (private): https://youtube.com/watch?v={response['id']}")


# --- FLASK APP (for Render) ---
app = Flask(__name__)

@app.route("/run", methods=["GET"])
def run_pipeline():
    story_prompt = get_story_prompt()
    story = generate_story_and_art(story_prompt)
    images = generate_images(story["image_prompts"])
    audios = generate_audio(story["story_script"])
    intro = get_random_file(INTRO_FOLDER)
    outro = get_random_file(OUTRO_FOLDER)
    final = assemble_video(intro, images, audios, story["story_script"], outro)
    upload_to_youtube(final, story_prompt)
    return jsonify({"status": "success", "prompt": story_prompt})


# --- LOCAL TESTING ---
if __name__ == "__main__":
    app.run(host="0.0.0.0", port=5000)


# a
# a
# a
# a
# a
# a
# a
# a
# a
# a a
# a
# a
# a
# a
# a
# a
# a
# a
# import os
# import json
# import random
# import requests
# import google.generativeai as genai
# from moviepy.editor import (ImageClip, AudioFileClip, VideoFileClip,
#                             concatenate_videoclips, TextClip,
#                             CompositeVideoClip, vfx)
# from moviepy.audio.fx.all import audio_loop
# from google.oauth2.credentials import Credentials
# from googleapiclient.discovery import build
# from googleapiclient.http import MediaFileUpload

# # --- CONFIGURATION ---
# GEMINI_API_KEY = os.environ.get("GEMINI_API_KEY")
# CLIPDROP_API_KEY = os.environ.get("CLIPDROP_API_KEY")
# ELEVENLABS_API_KEY = os.environ.get("ELEVENLABS_API_KEY")

# YOUTUBE_SCOPES = ["https://www.googleapis.com/auth/youtube.upload"]
# YOUTUBE_TOKEN_FILE = "youtube_token.json"

# STORY_PROMPTS_FILE = "story_prompts.txt"
# NUM_SCENES = 6

# # Persistent disk path on Render
# DATA_DIR = "/var/data/storybot"
# ASSETS_DIR = os.path.join(DATA_DIR, "assets")
# os.makedirs(ASSETS_DIR, exist_ok=True)

# # File paths
# STORY_PROMPTS_FILE = os.path.join(DATA_DIR, "story_prompts.txt")
# YOUTUBE_TOKEN_FILE = os.path.join(DATA_DIR, "youtube_token.json")
# CREDENTIALS_FILE = "credentials.json"  # stays in secrets, not in git

# # Folders for assets
# INTRO_FOLDER = "intros"
# OUTRO_FOLDER = "outros"
# MUSIC_FOLDER = "music"
# ASSETS_FOLDER = "assets"

# os.makedirs(ASSETS_FOLDER, exist_ok=True)

# # --- HELPERS ---
# def get_random_file(folder):
#     files = [
#         os.path.join(folder, f) for f in os.listdir(folder)
#         if not f.startswith(".")
#     ]
#     return random.choice(files) if files else None

# def download_file(url, path):
#     r = requests.get(url, stream=True)
#     with open(path, "wb") as f:
#         for chunk in r.iter_content(1024):
#             f.write(chunk)

# # --- STORY PROMPTS ---
# def get_story_prompt():
#     if not os.path.exists(STORY_PROMPTS_FILE):
#         open(STORY_PROMPTS_FILE, "w").close()

#     with open(STORY_PROMPTS_FILE, "r+", encoding="utf-8") as f:
#         lines = [line.strip() for line in f if line.strip()]

#         if not lines:  # empty → refill with 10 prompts
#             print("No prompts found. Generating 10 fresh prompts...")
#             genai.configure(api_key=GEMINI_API_KEY)
#             model = genai.GenerativeModel("gemini-1.5-flash")
#             prompt = """Generate 10 unique children's story themes.
#             Keep them short (5-7 words each), imaginative, and kid-friendly.
#             Return them as a JSON array of strings."""
#             response = model.generate_content(prompt)
#             prompts = json.loads(response.text.strip().replace("```json",
#                                                                "").replace(
#                                                                    "```", ""))
#             with open(STORY_PROMPTS_FILE, "w", encoding="utf-8") as fw:
#                 fw.writelines([s + "\n" for s in prompts])
#             return prompts[0]

#         # take first prompt & rotate
#         prompt = lines[0]
#         f.seek(0)
#         f.truncate()
#         f.writelines([line + "\n" for line in lines[1:]])
#         return prompt

# # --- STORY + ART ---
# def generate_story_and_art(story_prompt):
#     print("Generating story + art prompts...")
#     genai.configure(api_key=GEMINI_API_KEY)
#     model = genai.GenerativeModel("gemini-1.5-flash")
#     req = f"""
#     You are a children's author.
#     Create a story for theme "{story_prompt}".
#     Return JSON with:
#     "story_script": {NUM_SCENES} short paragraphs,
#     "image_prompts": {NUM_SCENES} illustration prompts (watercolor style).
#     """
#     resp = model.generate_content(req)
#     return json.loads(resp.text.strip().replace("```json",
#                                                 "").replace("```", ""))

# # --- IMAGE GEN ---
# def generate_images(prompts):
#     paths = []
#     for i, p in enumerate(prompts):
#         print(f"Generating image {i+1}...")
#         api_url = "https://api.clipdrop.co/text-to-image/v1"
#         headers = {"x-api-key": CLIPDROP_API_KEY}
#         files = {"prompt": (None, p)}
#         r = requests.post(api_url, headers=headers, files=files)
#         out = f"{ASSETS_FOLDER}/scene_{i+1}.png"
#         with open(out, "wb") as f:
#             f.write(r.content)
#         paths.append(out)
#     return paths

# # --- AUDIO (ElevenLabs) ---
# def generate_audio(script):
#     paths = []
#     for i, text in enumerate(script):
#         print(f"Generating narration {i+1}...")
#         url = "https://api.elevenlabs.io/v1/text-to-speech/exAVe5bpxUBsYwX6aJ6N"  # default voice
#         headers = {
#             "xi-api-key": ELEVENLABS_API_KEY,
#             "Content-Type": "application/json"
#         }
#         data = {
#             "text": text,
#             "voice_settings": {
#                 "stability": 0.7,
#                 "similarity_boost": 0.7
#             }
#         }
#         r = requests.post(url, headers=headers, json=data)
#         out = f"{ASSETS_FOLDER}/scene_{i+1}.mp3"
#         with open(out, "wb") as f:
#             f.write(r.content)
#         paths.append(out)
#     return paths

# # --- VIDEO ASSEMBLY ---
# def assemble_video(intro, images, audios, script, outro):
#     print("Assembling video...")
#     clips = []

#     # intro clip
#     if intro:
#         clips.append(
#             VideoFileClip(intro).subclip(0,
#                                          min(5,
#                                              VideoFileClip(intro).duration)))

#     # pick random music
#     music_file = get_random_file(MUSIC_FOLDER)
#     music = AudioFileClip(music_file) if music_file else None

#     for i, (img, audio, text) in enumerate(zip(images, audios, script)):
#         audio_clip = AudioFileClip(audio)
#         img_clip = ImageClip(img).set_duration(
#             audio_clip.duration).resize(height=720)

#         # subtle pan/zoom
#         img_clip = img_clip.fx(vfx.resize, width=1280).set_position("center")

#         # subtitles
#         txt_clip = TextClip(txt=text,
#                             fontsize=32,
#                             color="white",
#                             font="Arial-Bold",
#                             stroke_color="black",
#                             stroke_width=2,
#                             size=(1200, None),
#                             method="caption").set_duration(
#                                 audio_clip.duration).set_position(
#                                     ("center", "bottom"))

#         scene = CompositeVideoClip([img_clip, txt_clip]).set_audio(audio_clip)

#         # add bg music quietly
#         if music:
#             bg = audio_loop(music, duration=scene.duration).volumex(0.2)
#             scene = scene.set_audio(
#                 scene.audio.set_duration(scene.duration).fx(
#                     audio_loop, duration=scene.duration))
#             scene = scene.set_audio(
#                 scene.audio.set_fps(44100).volumex(1.0).audio_fadein(
#                     0.5).audio_fadeout(0.5).set_duration(scene.duration).fx(
#                         audio_loop, duration=scene.duration))
#         clips.append(scene)

#     # outro clip
#     if outro:
#         clips.append(
#             VideoFileClip(outro).subclip(0,
#                                          min(5,
#                                              VideoFileClip(outro).duration)))

#     final = concatenate_videoclips(clips, method="compose")
#     out_path = "final_story.mp4"
#     final.write_videofile(out_path, fps=24)
#     return out_path

# # --- THUMBNAIL GEN ---
# def generate_thumbnail(story_prompt):
#     print("Generating thumbnail...")
#     genai.configure(api_key=GEMINI_API_KEY)
#     model = genai.GenerativeModel("gemini-1.5-flash")

#     thumb_prompt = f"""
#     Create a short, colorful illustration prompt for a children's story video thumbnail.
#     Theme: "{story_prompt}".
#     Style: bright, playful, cartoonish, kid-friendly, very eye-catching.
#     Focus: main character or magical element, minimal text, 1280x720 composition.
#     """

#     resp = model.generate_content(thumb_prompt)
#     clean_prompt = resp.text.strip().replace("```", "")

#     api_url = "https://api.clipdrop.co/text-to-image/v1"
#     headers = {"x-api-key": CLIPDROP_API_KEY}
#     files = {"prompt": (None, clean_prompt)}
#     r = requests.post(api_url, headers=headers, files=files)

#     out = f"{ASSETS_FOLDER}/thumbnail.png"
#     with open(out, "wb") as f:
#         f.write(r.content)
#     return out

# def upload_to_youtube(video, story_prompt):
#     print("Uploading to YouTube (private for review)...")
#     genai.configure(api_key=GEMINI_API_KEY)
#     model = genai.GenerativeModel("gemini-1.5-flash")
#     meta_prompt = f"""
#     Generate YouTube metadata for a kids story: "{story_prompt}".
#     JSON with: "title", "description", "tags".
#     """
#     resp = model.generate_content(meta_prompt)
#     meta = json.loads(resp.text.strip().replace("```json",
#                                                 "").replace("```", ""))

#     creds = Credentials.from_authorized_user_file(YOUTUBE_TOKEN_FILE,
#                                                   YOUTUBE_SCOPES)
#     youtube = build("youtube", "v3", credentials=creds)

#     # Generate thumbnail
#     thumbnail_path = generate_thumbnail(story_prompt)

#     body = {
#         "snippet": {
#             "title": meta["title"],
#             "description": meta["description"],
#             "tags": meta["tags"],
#             "categoryId": "1"
#         },
#         "status": {
#             "privacyStatus": "private"
#         }  # REVIEW FIRST
#     }

#     request = youtube.videos().insert(part=",".join(body.keys()),
#                                       body=body,
#                                       media_body=MediaFileUpload(
#                                           video, chunksize=-1, resumable=True))
#     response = request.execute()

#     # Upload thumbnail
#     youtube.thumbnails().set(
#         videoId=response["id"],
#         media_body=MediaFileUpload(thumbnail_path)).execute()

#     print(f"Uploaded (private): https://youtube.com/watch?v={response['id']}")

# # # --- YOUTUBE UPLOAD ---
# # def upload_to_youtube(video, story_prompt):
# #     print("Uploading to YouTube (private for review)...")
# #     genai.configure(api_key=GEMINI_API_KEY)
# #     model = genai.GenerativeModel("gemini-1.5-flash")
# #     meta_prompt = f"""
# #     Generate YouTube metadata for a kids story: "{story_prompt}".
# #     JSON with: "title", "description", "tags".
# #     """
# #     resp = model.generate_content(meta_prompt)
# #     meta = json.loads(resp.text.strip().replace("```json",
# #                                                 "").replace("```", ""))

# #     creds = Credentials.from_authorized_user_file(YOUTUBE_TOKEN_FILE,
# #                                                   YOUTUBE_SCOPES)
# #     youtube = build("youtube", "v3", credentials=creds)

# #     body = {
# #         "snippet": {
# #             "title": meta["title"],
# #             "description": meta["description"],
# #             "tags": meta["tags"],
# #             "categoryId": "1"  # Film/Animation/Education
# #         },
# #         "status": {
# #             "privacyStatus": "private"
# #         }  # REVIEW FIRST!
# #     }

# #     request = youtube.videos().insert(part=",".join(body.keys()),
# #                                       body=body,
# #                                       media_body=MediaFileUpload(
# #                                           video, chunksize=-1, resumable=True))
# #     response = request.execute()
# #     print(f"Uploaded (private): https://youtube.com/watch?v={response['id']}")

# # --- MAIN ---
# if __name__ == "__main__":
#     print("--- Starting Storybook Automation ---")
#     story_prompt = get_story_prompt()
#     story = generate_story_and_art(story_prompt)
#     images = generate_images(story["image_prompts"])
#     audios = generate_audio(story["story_script"])

#     intro = get_random_file(INTRO_FOLDER)
#     outro = get_random_file(OUTRO_FOLDER)

#     final = assemble_video(intro, images, audios, story["story_script"], outro)
#     upload_to_youtube(final, story_prompt)
#     print("--- Complete (check YouTube Studio to publish manually) ---")

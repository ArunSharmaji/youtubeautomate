import os
import os.path
import json
import requests
import random
import google.generativeai as genai
from gtts import gTTS
from moviepy.editor import (
    ImageClip, AudioFileClip, concatenate_videoclips,
    TextClip, CompositeVideoClip, VideoFileClip, vfx, CompositeAudioClip
)
from moviepy.audio.fx.all import audio_loop
from google.oauth2.credentials import Credentials
from googleapiclient.discovery import build
from googleapiclient.http import MediaFileUpload
from flask import Flask, jsonify

# --- CONFIGURATION for Render ---
GEMINI_API_KEY = os.environ.get("GEMINI_API_KEY")
CLIPDROP_API_KEY = os.environ.get("CLIPDROP_API_KEY")
ELEVENLABS_API_KEY = os.environ.get("ELEVENLABS_API_KEY")
YOUTUBE_SCOPES = ["https://www.googleapis.com/auth/youtube.upload"]

# --- PATHS for Render's Persistent Disk ---
# This path MUST exactly match your disk's "Mount Path" in Render's settings.
STORAGE_PATH = "/var/data/storybot" 
YOUTUBE_TOKEN_FILE = os.path.join(STORAGE_PATH, "youtube_token.json")
STORY_PROMPTS_FILE = os.path.join(STORAGE_PATH, "story_prompts.txt")
ASSETS_DIR = os.path.join(STORAGE_PATH, "assets") # For temporary generated files

# These folders are for STATIC assets you upload to your GitHub repo
MUSIC_FOLDER = "music" 
INTRO_FOLDER = "intros"
OUTRO_FOLDER = "outros"

NUM_SCENES = 6

# --- INITIALIZATION ---
app = Flask(__name__)
# We create the necessary persistent directories when the app starts
os.makedirs(ASSETS_DIR, exist_ok=True)


# --- HELPERS ---
def get_random_file_from_repo(folder):
    """Gets a random file from a folder in the GitHub repo."""
    if not os.path.exists(folder) or not os.listdir(folder):
        return None
    files = [os.path.join(folder, f) for f in os.listdir(folder) if not f.startswith(".")]
    return random.choice(files) if files else None

# --- STORY PROMPTS HANDLER ---
def get_story_prompt():
    os.makedirs(STORAGE_PATH, exist_ok=True)
    if not os.path.exists(STORY_PROMPTS_FILE):
        open(STORY_PROMPTS_FILE, "w").close()

    with open(STORY_PROMPTS_FILE, "r+", encoding="utf-8") as f:
        lines = [line.strip() for line in f if line.strip()]
        if not lines:
            print("No prompts found. Generating 10 fresh prompts...")
            genai.configure(api_key=GEMINI_API_KEY)
            model = genai.GenerativeModel("gemini-1.5-flash")
            prompt = "Generate 10 unique children's story themes as a JSON array of strings."
            response = model.generate_content(prompt)
            story_prompts = json.loads(response.text.strip().replace("```json", "").replace("```", ""))
            with open(STORY_PROMPTS_FILE, "w", encoding="utf-8") as fw:
                fw.writelines([s + "\n" for s in story_prompts])
            return story_prompts[0]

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
    You are a creative children's author. Create a story for theme "{story_prompt}".
    Return JSON with: "story_script": {NUM_SCENES} short paragraphs, "image_prompts": {NUM_SCENES} art prompts in watercolor children's style.
    """
    resp = model.generate_content(req)
    data = json.loads(resp.text.strip().replace("```json", "").replace("```", ""))
    return data

# --- IMAGE GEN ---
def generate_images(prompts):
    paths = []
    for i, p in enumerate(prompts):
        print(f"🖼  Generating image {i+1}...")
        api_url = "https://api.clipdrop.co/text-to-image/v1"
        headers = {"x-api-key": CLIPDROP_API_KEY}
        files = {"prompt": (None, p)}
        r = requests.post(api_url, headers=headers, files=files)
        r.raise_for_status()
        out_path = os.path.join(ASSETS_DIR, f"scene_{i+1}.png")
        with open(out_path, "wb") as f:
            f.write(r.content)
        paths.append(out_path)
    return paths

# --- NARRATION (gTTS) ---
def generate_audio(script):
    paths = []
    for i, text in enumerate(script):
        print(f"🎤 Generating narration {i+1}...")
        tts = gTTS(text=text, lang='en')
        out_path = os.path.join(ASSETS_DIR, f"scene_{i+1}.mp3")
        tts.save(out_path)
        paths.append(out_path)
    return paths

# --- VIDEO ASSEMBLY ---
def assemble_video(images, audios, script):
    print("🎬 Assembling video...")
    clips = []
    intro_path = get_random_file_from_repo(INTRO_FOLDER)
    outro_path = get_random_file_from_repo(OUTRO_FOLDER)
    music_path = get_random_file_from_repo(MUSIC_FOLDER)

    if intro_path:
        intro_clip = VideoFileClip(intro_path)
        clips.append(intro_clip.subclip(0, min(5, intro_clip.duration)))

    music_clip = AudioFileClip(music_path) if music_path else None

    for i, (img_path, audio_path, text) in enumerate(zip(images, audios, script)):
        audio_clip = AudioFileClip(audio_path)
        img_clip = ImageClip(img_path).set_duration(audio_clip.duration)
        
        img_w, img_h = img_clip.size
        zoom_factor = 1.2
        img_clip_zoomed = img_clip.resize(height=int(img_h * zoom_factor)).fx(vfx.crop, width=img_w, height=img_h, x_center=int(img_w*zoom_factor/2), y_center=int(img_h*zoom_factor/2))
        
        txt_clip = TextClip(
            txt=text, fontsize=32, color="white", font="Arial-Bold",
            stroke_color="black", stroke_width=2, size=(img_clip.w * 0.9, None), method="caption"
        ).set_duration(audio_clip.duration).set_position(("center", "bottom"))

        scene_audio = CompositeAudioClip([audio_clip])
        if music_clip:
            bg_music = audio_loop(music_clip, duration=audio_clip.duration).volumex(0.15)
            scene_audio = CompositeAudioClip([audio_clip, bg_music])

        scene = CompositeVideoClip([img_clip_zoomed, txt_clip]).set_audio(scene_audio)
        clips.append(scene)

    if outro_path:
        outro_clip = VideoFileClip(outro_path)
        clips.append(outro_clip.subclip(0, min(5, outro_clip.duration)))

    final = concatenate_videoclips(clips, method="compose")
    out_path = os.path.join(ASSETS_DIR, "final_story.mp4")
    final.write_videofile(out_path, fps=24, threads=2) # Added threads for performance
    return out_path

# --- THUMBNAIL GEN ---
def generate_thumbnail(story_prompt):
    print("🖼  Generating thumbnail...")
    genai.configure(api_key=GEMINI_API_KEY)
    model = genai.GenerativeModel("gemini-1.5-flash")
    thumb_prompt = f"""Create a short, colorful illustration prompt for a children's story video thumbnail. Theme: "{story_prompt}". Style: bright, playful, cartoonish, kid-friendly, very eye-catching."""
    resp = model.generate_content(thumb_prompt)
    clean_prompt = resp.text.strip()

    api_url = "https://api.clipdrop.co/text-to-image/v1"
    headers = {"x-api-key": CLIPDROP_API_KEY}
    files = {"prompt": (None, clean_prompt)}
    r = requests.post(api_url, headers=headers, files=files)
    r.raise_for_status()

    out_path = os.path.join(ASSETS_DIR, "thumbnail.png")
    with open(out_path, "wb") as f:
        f.write(r.content)
    return out_path

# --- YOUTUBE UPLOAD ---
def upload_to_youtube(video_path, story_prompt):
    print("📤 Uploading to YouTube (private for review)...")
    creds = Credentials.from_authorized_user_file(YOUTUBE_TOKEN_FILE, YOUTUBE_SCOPES)
    youtube = build("youtube", "v3", credentials=creds)
    thumbnail_path = generate_thumbnail(story_prompt)

    body = {
        "snippet": {
            "title": story_prompt.title(),
            "description": f"A wonderful bedtime story about {story_prompt}. Enjoy this read-aloud story for kids!",
            "tags": ["kids story", "read aloud", "childrens book", "bedtime story", story_prompt],
            "categoryId": "27", # Education
        },
        "status": {"privacyStatus": "private"},
    }

    request = youtube.videos().insert(
        part=",".join(body.keys()), body=body,
        media_body=MediaFileUpload(video_path, chunksize=-1, resumable=True)
    )
    response = request.execute()

    youtube.thumbnails().set(
        videoId=response["id"],
        media_body=MediaFileUpload(thumbnail_path)
    ).execute()
    print(f"✅ Uploaded (private): https://youtube.com/watch?v={response['id']}")

# --- FLASK APP (for Render) ---
@app.route("/run", methods=["GET"])
def run_pipeline():
    try:
        story_prompt = get_story_prompt()
        if not story_prompt:
            return jsonify({"status": "error", "message": "No story prompts available."}), 500
            
        story = generate_story_and_art(story_prompt)
        images = generate_images(story["image_prompts"])
        audios = generate_audio(story["story_script"])
        final_video = assemble_video(images, audios, story["story_script"])
        upload_to_youtube(final_video, story_prompt)
        return jsonify({"status": "success", "prompt": story_prompt})
    except Exception as e:
        print(f"An error occurred in the pipeline: {e}")
        return jsonify({"status": "error", "message": str(e)}), 500

# --- Render Entry Point ---
if __name__ == "__main__":
    port = int(os.environ.get('PORT', 10000))
    # We only need to run the Flask app, not the whole pipeline on startup
    app.run(host="0.0.0.0", port=port)


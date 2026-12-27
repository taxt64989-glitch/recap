import json, os, subprocess, tempfile, time, wave
import streamlit as st

TTS_MODEL = "gemini-3.1-flash-tts-preview"

def run(*args):
    subprocess.run(["ffmpeg", "-y", "-v", "error", *args], check=True)

def duration(path):
    return float(subprocess.check_output(["ffprobe", "-v", "error", "-show_entries",
        "format=duration", "-of", "csv=p=0", path]))

def fit_audio(src, out, seconds):
    """Speed up / slow down the voice a little, then pad or cut to the block length."""
    tempo = min(1.5, max(0.9, duration(src) / seconds))
    run("-i", src, "-af", f"atempo={tempo},apad", "-t", str(seconds), "-ar", "48000", out)

def render(video, audios, out, blur_from, blur_height, work):
    lst = os.path.join(work, "list.txt")
    with open(lst, "w") as f:
        f.writelines(f"file '{os.path.abspath(a)}'\n" for a in audios)
    voice = os.path.join(work, "voice.wav")
    run("-f", "concat", "-safe", "0", "-i", lst, "-c", "copy", voice)
    pre = "[0:v]null[v0];"
    if blur_height > 0:   # hide the original captions
        y, h = blur_from / 100, min(blur_height, 100 - blur_from) / 100
        pre = (f"[0:v]split[a][b];[b]crop=iw:ih*{h}:0:ih*{y},gblur=sigma=25[bl];"
               f"[a][bl]overlay=0:H*{y}[v0];")
    graph = pre + ("[v0]split[x][y];"
        "[x]scale=720:1280:force_original_aspect_ratio=increase,crop=720:1280,gblur=sigma=30[bg];"
        "[y]scale=720:1280:force_original_aspect_ratio=decrease[fg];"
        "[bg][fg]overlay=(W-w)/2:(H-h)/2,format=yuv420p[v]")
    run("-i", video, "-i", voice, "-filter_complex", graph, "-map", "[v]", "-map", "1:a",
        "-c:v", "libx264", "-preset", "veryfast", "-c:a", "aac", "-t", str(duration(video)), out)

def make_script(client, video, lang, style, cta):
    from google.genai import types
    f = client.files.upload(file=video)
    while f.state.name == "PROCESSING":
        time.sleep(3)
        f = client.files.get(name=f.name)
    total = duration(video)
    prompt = f"""You are a movie-recap narrator. Watch the video and write a narration in {lang},
style: {style}. Split 0 to {total:.2f}s into consecutive blocks of 8-15 seconds with no gaps.
About 2.3 words per second. End the last block with this call to action: {cta}
Return JSON: {{"blocks":[{{"start":0,"end":10,"text":""}}],"title":"","description":"","hashtags":""}}"""
    r = client.models.generate_content(model=st.session_state.model, contents=[f, prompt],
        config=types.GenerateContentConfig(response_mime_type="application/json"))
    return json.loads(r.text)

def speak(client, text, voice, out):
    from google.genai import types
    r = client.models.generate_content(model=TTS_MODEL, contents=text,
        config=types.GenerateContentConfig(response_modalities=["AUDIO"],
            speech_config=types.SpeechConfig(voice_config=types.VoiceConfig(
                prebuilt_voice_config=types.PrebuiltVoiceConfig(voice_name=voice)))))
    with wave.open(out, "wb") as w:
        w.setnchannels(1); w.setsampwidth(2); w.setframerate(24000)
        w.writeframes(r.candidates[0].content.parts[0].inline_data.data)

def main():
    st.title("🎬 Recap Studio")
    key = st.text_input("Gemini API key", type="password")
    st.text_input("Model (analysis)", "gemini-flash-latest", key="model")
    up = st.file_uploader("Video", type=["mp4", "mov"])
    lang = st.selectbox("Language", ["Moroccan Darija", "Modern Standard Arabic", "French", "English"])
    style = st.selectbox("Style", ["Natural", "Street slang", "Cinematic"])
    voice = st.selectbox("Voice", ["Despina", "Aoede", "Kore", "Puck", "Charon"])
    cta = st.text_input("Call to action", "Follow for the next part")
    top = st.slider("Blur starts at (% from top)", 0, 95, 75)
    height = st.slider("Blur height % (0 = off)", 0, 50, 15)
    if not (up and key):
        return
    from google import genai
    client = genai.Client(api_key=key)
    work = st.session_state.setdefault("work", tempfile.mkdtemp())
    video = os.path.join(work, "input.mp4")
    with open(video, "wb") as f:
        f.write(up.getbuffer())
    if st.button("1. Write script"):
        with st.spinner("Gemini is watching..."):
            data = make_script(client, video, lang, style, cta)
        st.session_state.script = json.dumps(data, ensure_ascii=False, indent=2)
    if "script" not in st.session_state:
        return
    script = st.text_area("Edit the script if needed", key="script", height=350)
    if st.button("2. Produce video"):
        data, audios, bar = json.loads(script), [], st.progress(0.0)
        for i, b in enumerate(data["blocks"]):
            raw, fit = os.path.join(work, f"r{i}.wav"), os.path.join(work, f"a{i}.wav")
            speak(client, b["text"], voice, raw)
            fit_audio(raw, fit, b["end"] - b["start"])
            audios.append(fit)
            bar.progress((i + 1) / len(data["blocks"]))
        out = os.path.join(work, "recap.mp4")
        render(video, audios, out, top, height, work)
        st.session_state.out = out
        st.session_state.seo = f"{data['title']}\n\n{data['description']}\n\n{data['hashtags']}"
    if "out" in st.session_state:   # stays visible after a download on the phone
        st.video(st.session_state.out)
        with open(st.session_state.out, "rb") as f:
            st.download_button("Download video", f.read(), "recap.mp4")
        st.download_button("Download SEO.txt", st.session_state.seo, "SEO.txt")

if __name__ == "__main__":
    main()

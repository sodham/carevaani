"""Generate SYNTHETIC attendant voice notes (simulated voices) for demo/testing."""
import asyncio, subprocess, json, pathlib
import edge_tts, imageio_ffmpeg
FF = imageio_ffmpeg.get_ffmpeg_exe()
OUT = pathlib.Path('web/samples')
SAMPLES = {
 'P001': ('te-IN-ShrutiNeural', 'నమస్కారం. లక్ష్మి గారి ఉదయం రిపోర్ట్. బీపీ నూట డెబ్బై రెండు బై తొంభై ఎనిమిది వచ్చింది. షుగర్ ఫాస్టింగ్ నూట ఎనభై రెండు. మెట్‌ఫార్మిన్, అమ్లోడిపిన్ రెండూ ఇచ్చాను. టిఫిన్‌లో రెండు ఇడ్లీలు తిన్నారు. బాత్రూమ్ దగ్గర కొంచెం కళ్ళు తిరుగుతున్నాయి అన్నారు, గోడ పట్టుకుని నిలబడ్డారు, కింద పడలేదు.'),
 'P002': ('hi-IN-SwaraNeural', 'रमेश जी की शाम की रिपोर्ट। बीपी एक सौ चौंतीस बटा बयासी, पल्स अठासी। रात वाली खून पतला करने की दवा, एपिक्साबान, अभी तक नहीं दी, डिब्बा खाली है। खाना खाते समय दो बार खांसी आई। फिज़ियो एक बार किया।'),
 'P003': ('ta-IN-PallaviNeural', 'மீனாட்சி அம்மாவின் காலை அறிக்கை. ஆக்ஸிஜன் எண்பத்தொன்பது சதவீதம். காய்ச்சல் நூறு புள்ளி எட்டு. இன்ஹேலர் கொடுத்தேன். இன்று காலை கொஞ்சம் குழப்பமாக இருக்கிறார், இன்று என்ன நாள் என்று தெரியவில்லை.'),
}
async def main():
    meta = {}
    for pid, (voice, text) in SAMPLES.items():
        mp3 = OUT / f'{pid}.mp3'
        await edge_tts.Communicate(text, voice, rate='-8%').save(str(mp3))
        # 16 kHz mono PCM16 raw for streaming into Gemini Live
        subprocess.run([FF, '-y', '-loglevel', 'error', '-i', str(mp3), '-ac', '1', '-ar', '16000', '-f', 's16le', str(OUT / f'{pid}.pcm')], check=True)
        meta[pid] = {'voice': voice, 'text': text}
    (OUT / 'samples.json').write_text(json.dumps(meta, ensure_ascii=False, indent=1), encoding='utf-8')
    print('ok', [p.name for p in OUT.iterdir()])
asyncio.run(main())

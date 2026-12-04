"""Smoke test: stream a sample voice note through /ws/live exactly like the browser does."""
import asyncio, json, sys, time, pathlib
import websockets
async def main(pid='P001', port=8765):
    pcm = pathlib.Path(f'web/samples/{pid}.pcm').read_bytes()
    t0 = time.time(); out_audio = 0
    async with websockets.connect(f'ws://localhost:{port}/ws/live?mode=attendant&patient_id={pid}&note=1', max_size=None) as ws:
        print(json.loads(await ws.recv()))
        async def send():
            for i in range(0, len(pcm), 3200):
                await ws.send(pcm[i:i+3200]); await asyncio.sleep(0.1)
            await ws.send(b'\x00' * 32000); await ws.send(json.dumps({'type': 'audio_end'}))
        asyncio.create_task(send())
        said = ''; got_result = False
        while True:
            try: m = await asyncio.wait_for(ws.recv(), 60)
            except asyncio.TimeoutError: print('timeout'); break
            if isinstance(m, bytes): out_audio += len(m); continue
            e = json.loads(m)
            if e['type'] == 'said': said += e['text']
            elif e['type'] == 'turn_complete':
                if said:
                    print(f'[{time.time()-t0:.1f}s] SAID:', said); said = ''
                    if got_result: break
            elif e['type'] == 'visit_result':
                r = e['result']; got_result = True
                print(f"[{time.time()-t0:.1f}s] RESULT {r['status']} via {r['model']} in {r['seconds']}s:", [(f['severity'], f['title']) for f in r['flags']])
                print('   family:', r['family_message']['state'], r['family_message']['text'][:160])
            elif e['type'] in ('tool_call', 'error'): print(f"[{time.time()-t0:.1f}s]", e['type'], json.dumps(e.get('args') or e.get('message'), ensure_ascii=False)[:400])
    print(f'audio out: {out_audio/48000:.1f}s of speech')
asyncio.run(main(*sys.argv[1:2]))

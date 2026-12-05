import asyncio, os
import certifi
from dotenv import load_dotenv
from google import genai

os.environ["SSL_CERT_FILE"] = certifi.where()  # Required on macOS for Live WebSockets
load_dotenv()

async def main():
    client = genai.Client()
    config = {
        "response_modalities": ["AUDIO"],
        "output_audio_transcription": {},
    }
    print("Connecting to gemini-3.8-live in us-central1...")
    async with client.aio.live.connect(model="gemini-3.8-live", config=config) as session:
        print("Connected! Sending Hinglish test prompt...")
        await session.send_realtime_input(
            text="Bay 2 mein 40 cement bags aaye hain. Confirm in one short Hinglish sentence."
        )
        chunks = 0
        async for response in session.receive():
            sc = response.server_content
            if sc:
                if sc.output_transcription and sc.output_transcription.text:
                    print(sc.output_transcription.text, end="", flush=True)
                if sc.model_turn:
                    for part in sc.model_turn.parts:
                        if part.inline_data and part.inline_data.data:
                            chunks += 1
                if sc.turn_complete:
                    break
        print(f"\nSuccess! Received {chunks} native 24kHz audio chunks.")

asyncio.run(main())
import os, asyncio, aiohttp

ARI=os.getenv("ARI_BASE_URL","http://asterisk:8088")
U=os.getenv("ARI_USER","ariuser")
P=os.getenv("ARI_PASS","aripass")
APP=os.getenv("ARI_APP","voicegw")

ws = ARI.replace("http://","ws://").replace("https://","wss://") + f"/ari/events?app={APP}"
print("WS URL:", ws)

async def main():
    auth = aiohttp.BasicAuth(U, P)
    async with aiohttp.ClientSession() as s:
        try:
            async with s.ws_connect(ws, auth=auth, heartbeat=10) as w:
                print("WS CONNECTED ✅")
                try:
                    msg = await asyncio.wait_for(w.receive(), timeout=2)
                    print("RECV:", msg.type, msg.data)
                except asyncio.TimeoutError:
                    print("No event yet (ok) ⏳")
        except Exception as e:
            print("WS FAILED ❌:", repr(e))

asyncio.run(main())

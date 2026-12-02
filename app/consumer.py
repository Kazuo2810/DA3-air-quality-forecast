import asyncio,json,logging,httpx,websockets
from .config import BUFFER_HOURS,OBSERVATION_HTTP_URL,OBSERVATION_WS_URL,RECONNECT_MIN_SECONDS,RECONNECT_MAX_SECONDS
def events(p):
 if isinstance(p,list):return p
 if isinstance(p,dict):
  if isinstance(p.get("observations"),list):return [p]
  for k in ("events","data","items","history"):
   if isinstance(p.get(k),list):return p[k]
 return []
async def store_forecasts(state, history):
 if history is None or not history.url:return
 forecasts=[row.copy() for row in state.forecasts.values() if row["source_sequence"] == state.last_sequence]
 try:await asyncio.to_thread(history.save,forecasts)
 except Exception:logging.getLogger(__name__).exception("Could not save DA3 forecasts")

async def backfill(state, model, horizon, history=None):
    window = min(BUFFER_HOURS, 500)
    async with httpx.AsyncClient(timeout=25) as client:
        session = await client.get(OBSERVATION_HTTP_URL + "/api/v1/live")
        session.raise_for_status()
        metadata = session.json()
        after = max(-1, metadata["current_sequence"] - window)
        if state.session_id == metadata["session_id"] and state.last_sequence is not None:
            after = max(after, state.last_sequence)
        response = await client.get(
            OBSERVATION_HTTP_URL + "/api/v1/live/events",
            params={"after_sequence": after, "limit": window},
        )
        response.raise_for_status()

    updated = False
    for event in events(response.json()):
        if state.append(event):
            updated = True
    if updated:
        await asyncio.to_thread(state.predict, model, horizon)
        await store_forecasts(state, history)

async def consume(state,model,horizon,history=None):
 delay=RECONNECT_MIN_SECONDS
 while True:
  try:
   try:await backfill(state,model,horizon,history)
   except Exception as e:state.last_error=f"HTTP backfill: {type(e).__name__}: {e}"
   url=OBSERVATION_WS_URL.replace("https://","wss://").replace("http://","ws://")
   async with websockets.connect(url+"/ws/v1/live",ping_interval=20,ping_timeout=20,open_timeout=30,max_size=8388608) as ws:
    state.consumer_connected=True;state.last_error=None;delay=RECONNECT_MIN_SECONDS
    async for msg in ws:
     p=json.loads(msg);batch=events(p) or ([p] if isinstance(p,dict) else [])
     updated=False
     for e in batch:
      if state.append(e):updated=True
     if updated:
      await asyncio.to_thread(state.predict,model,horizon)
      await store_forecasts(state,history)
  except asyncio.CancelledError:state.consumer_connected=False;raise
  except Exception as e:
   state.consumer_connected=False;state.last_error=str(e);await asyncio.sleep(delay);delay=min(delay*2,RECONNECT_MAX_SECONDS)

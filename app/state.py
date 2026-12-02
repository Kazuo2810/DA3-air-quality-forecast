from collections import defaultdict,deque
from datetime import datetime,timezone
import pandas as pd
from .feature_builder import normalize,build_latest
class RealtimeState:
 def __init__(self,size=48,model_version=None):
  self.model_version=model_version
  self.buffers=defaultdict(lambda:deque(maxlen=size));self.forecasts={};self.session_id=None;self.last_sequence=None;self.consumer_connected=False;self.last_event_at=None;self.last_error=None
 def append(self,event):
  sid=event.get("session_id")
  if sid and sid!=self.session_id:self.buffers.clear();self.forecasts.clear();self.last_sequence=None;self.session_id=sid
  seq=event.get("sequence")
  if seq is not None and self.last_sequence is not None and seq<=self.last_sequence:return False
  ts=event.get("source_datetime") or event.get("timestamp");obs=event.get("observations") or event.get("data") or []
  if isinstance(obs,dict):obs=obs.get("observations",[])
  for item in obs:
   row=normalize(item,ts)
   if row.get("source_datetime") is not None:self.buffers[str(row.get("station","unknown"))].append(row)
  if seq is not None:self.last_sequence=seq
  self.last_event_at=datetime.now(timezone.utc).isoformat();return True
 def predict(self,model,horizon):
  if model is None:return
  pending=[]
  for station,rows in self.buffers.items():
   features=build_latest(pd.DataFrame(list(rows)))
   if features is None:continue
   latest=sorted(rows,key=lambda x:x["source_datetime"])[-1]
   timestamp=pd.Timestamp(latest["source_datetime"])
   pending.append((station,features,latest,timestamp))
  if not pending:return
  try:
   predictions=model.predict([item[1] for item in pending])
   if len(predictions)!=len(pending):raise ValueError("Model API returned an unexpected prediction count")
  except Exception as exc:
   self.last_error=f"model prediction: {type(exc).__name__}"
   return
  for item,prediction in zip(pending,predictions):
   station,features,latest,timestamp=item
   self.forecasts[station]={
    "station":station,
    "observation_time":timestamp.isoformat(),
    "forecast_time":(timestamp+pd.Timedelta(hours=horizon)).isoformat(),
    "observed_pm25":float(latest["pm25"]) if pd.notna(latest.get("pm25")) else None,
    "predicted_pm25":max(0.0,float(prediction)),
    "horizon_hours":horizon,
    "model_version":self.model_version,
    "source_session_id":self.session_id,
    "source_sequence":self.last_sequence,
   }
  self.last_error=None
 def status(self):
  return {"consumer_connected":self.consumer_connected,"source_session_id":self.session_id,"last_sequence":self.last_sequence,"last_event_at":self.last_event_at,"last_error":self.last_error,"buffer_ready_stations":sum(len(v)>=25 for v in self.buffers.values()),"stations_in_buffer":len(self.buffers),"state":"ready" if self.forecasts else "warming_up"}

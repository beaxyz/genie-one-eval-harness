import json,time,sys
sys.path.insert(0,'.')
from mcp_client import Client
c=Client()
t0=time.time()
r=c.call("tools/call",{"name":"view_ask","arguments":{"question":"What is our current headcount?"}},timeout=120)
print(round(time.time()-t0,1),"s view_ask returned", flush=True)
json.dump(r,open('probe_view_ask.json','w'),indent=1)
res=(r or {}).get("result",{}); sc=res.get("structuredContent") or {}
print("structuredContent keys:", list(sc.keys()), flush=True)
print("content:", json.dumps(res.get("content"))[:800], flush=True)
cid=sc.get("conversation_id"); rid=sc.get("response_id")
n=0
while cid and rid and time.time()-t0<300:
    p=c.call("tools/call",{"name":"view_poll_response","arguments":{"conversation_id":cid,"response_id":rid}},timeout=60)
    n+=1; ps=(p or {}).get("result",{}).get("structuredContent") or {}
    st=ps.get("status")
    if n==1: print("poll keys:", list(ps.keys()), flush=True)
    if st and st!="in_progress":
        print(round(time.time()-t0,1),"s final status",st,"after",n,"polls", flush=True)
        json.dump(p,open('probe_poll_final.json','w'),indent=1); break
    time.sleep(1.5)
c.close()

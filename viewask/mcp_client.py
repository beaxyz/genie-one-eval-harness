"""Minimal stdio MCP client over `ug mcp-proxy` (auth handled by ug). Used to inspect and drive Genie One's view_ask."""
import json, subprocess, sys, threading, queue, time
UG = "/Users/beatrice.liew/.local/bin/ug"
URL = "https://fevm-app-demo.cloud.databricks.com/ai-gateway/mcp-services/system.ai.genie_one_mcp"
HOST = "https://fevm-app-demo.cloud.databricks.com"

class Client:
    def __init__(self, ui=True):
        self.p = subprocess.Popen([UG, "mcp-proxy", "--url", URL, "--host", HOST, "--profile", "app-demo"],
                                  stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, text=True, bufsize=1)
        self.q = queue.Queue(); self.n = 0
        threading.Thread(target=self._read, daemon=True).start()
        caps = {"extensions": {"io.modelcontextprotocol/ui": {"mimeTypes": ["text/html;profile=mcp-app"]}}} if ui else {}
        self.init = self.call("initialize", {"protocolVersion": "2025-06-18", "capabilities": caps,
                                             "clientInfo": {"name": "eval-client", "version": "0.1"}})
        self._send({"jsonrpc": "2.0", "method": "notifications/initialized"})
    def _read(self):
        for line in self.p.stdout: self.q.put(json.loads(line))
    def _send(self, m): self.p.stdin.write(json.dumps(m) + "\n"); self.p.stdin.flush()
    def call(self, method, params=None, timeout=600):
        self.n += 1; i = self.n
        self._send({"jsonrpc": "2.0", "id": i, "method": method, "params": params or {}})
        end = time.time() + timeout
        while time.time() < end:
            m = self.q.get(timeout=end - time.time())
            if m.get("id") == i: return m
    def close(self): self.p.terminate()

if __name__ == "__main__":
    c = Client()
    print(json.dumps(c.init, indent=1)[:1500])
    t = c.call("tools/list")
    for tool in t["result"]["tools"]:
        print("\n==", tool["name"]); print(json.dumps({k: v for k, v in tool.items() if k != "name"}, indent=1)[:2500])
    c.close()

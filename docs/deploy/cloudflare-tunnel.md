# Through a Cloudflare Tunnel

`cloudflared` connects out to Cloudflare, so no port is opened on your machine. The base program's own sign-in is the
real one. Cloudflare Access can stand in front of it as an outer gate; the program does not check Access tokens itself.

This recipe was not run while it was written, neither with `cloudflared` nor with a tunnel. What it says about them and
about Cloudflare's headers has not been checked against a live setup.

Use the unix socket with `trust = "proxy"`. With `trust = "none"` every request seems to come from the tunnel's one
address, so all visitors share one set of rate limits and password delays, and one stranger uses up everybody's tries.

## Configuration

```toml
[web]
public_url = "https://agents.example.com"

[[web.listen]]
address = "unix:/home/alice/.local/state/agentctl-core/run/proxy.sock"
trust = "proxy"
proxy_hops = 1
```

`cloudflared`'s configuration, with your tunnel's id:

```yaml
tunnel: TUNNEL-ID
credentials-file: /home/alice/.cloudflared/TUNNEL-ID.json
ingress:
  - hostname: agents.example.com
    service: unix:/home/alice/.local/state/agentctl-core/run/proxy.sock
  - service: http_status:404
```

The socket is yours alone, so run `cloudflared` as yourself (or see the group setting in
[reverse-proxy.md](reverse-proxy.md)).

Cloudflare's edge puts the visitor's address at the end of `X-Forwarded-For`; anything before it is the visitor's own
claim. `proxy_hops = 1` takes exactly that last entry. `Cf-Connecting-IP` and the other `cf-` headers are removed.

## First run

```
actl web serve --setup
```

Open the link it prints, at your public URL, and add a passkey, or a password with an authenticator code.

## Check

```
actl doctor --exposure
```

The result is the same as behind [a reverse proxy](reverse-proxy.md#check).

# Behind a reverse proxy with your own domain

A proxy (Caddy, nginx) takes HTTPS connections for your domain and passes them to the server through a unix socket.

Use the socket with `trust = "proxy"`, not a plain loopback address. With `trust = "none"` every request seems to come
from the proxy's one address, so all visitors share one set of rate limits and password delays, and one stranger uses up
everybody's tries. With `trust = "proxy"` each visitor is counted on their own address.

## Configuration

```toml
[web]
public_url = "https://agents.example.com"

[[web.listen]]
address = "unix:/home/alice/.local/state/agentctl-core/run/proxy.sock"
trust = "proxy"
proxy_hops = 1
```

That socket can be reached by you alone, which is enough when the proxy runs as you. A proxy that runs as another user
needs a directory it can enter and a group that both of you are in. These commands need root and were not run while
this page was written:

```
sudo groupadd actl-proxy
sudo usermod -aG actl-proxy alice
sudo usermod -aG actl-proxy caddy
sudo install -d -o alice -g actl-proxy -m 750 /var/lib/actl-proxy
```

Log in again and restart the proxy so that both see the new group, then use
`address = "unix:/var/lib/actl-proxy/proxy.sock"` and `group = "actl-proxy"`. The directory must belong to you and must
not be writable by the group. Anyone who can reach the socket can claim to be any visitor, so put nobody else in the
group.

## Caddy

```
agents.example.com {
	reverse_proxy unix//home/alice/.local/state/agentctl-core/run/proxy.sock
}
```

Caddy sends one `X-Forwarded-For` with the visitor's address when the visitor is not a proxy it trusts.

## nginx

```nginx
server {
    listen 443 ssl;
    server_name agents.example.com;
    ssl_certificate /etc/ssl/agents.example.com.pem;
    ssl_certificate_key /etc/ssl/agents.example.com.key;
    client_max_body_size 100m;

    location / {
        proxy_pass http://unix:/home/alice/.local/state/agentctl-core/run/proxy.sock:;
        proxy_http_version 1.1;
        proxy_set_header Connection "";
        proxy_set_header Host $host;
        proxy_set_header X-Forwarded-For $remote_addr;
        proxy_buffering off;
        proxy_read_timeout 1h;
    }
}
```

`X-Forwarded-For` is set, not appended to. Buffering is off so that live updates arrive at once.

The Caddy and nginx blocks above were run against the server on one machine, with test certificates and a port other
than 443: sign-in and live updates worked, and a forged `X-Forwarded-For` was not passed on.

## A proxy that cannot use a unix socket

A loopback TCP port works too, with `trust = "proxy"`, when the proxy proves itself by its address and by a secret it
sends in every request. Plain HTTP is fine here: it never leaves this machine, and the proxy speaks HTTPS to browsers.

```toml
[[web.listen]]
address = "127.0.0.1:8790"
trust = "proxy"
proxy_secret_file = "/home/alice/.config/agentctl-core/proxy-secret"   # 0600, at least 32 random bytes
proxy_peers = ["127.0.0.1"]
```

The proxy adds the header `X-Actl-Proxy-Secret` with the file's content (nginx: `proxy_set_header X-Actl-Proxy-Secret
"...";`). A request without it, or from another address, is refused. A listener on any other address without TLS is
refused whatever its trust.

## Headers that name a user

A sign-in method added by a plugin may read a user name from a header of the proxy, listed in `identity_headers`. List
a header there only when the proxy always sets it or removes it: otherwise any visitor can send it. Only names that
say who the caller is reach a method: `x-user`, `x-email`, or a name starting `x-auth`, `remote-`, `x-remote-`,
`x-webauth-`, `tailscale-` or `cf-`. `X-Forwarded-*` names never do; the server refuses to start with a
name that cannot reach a method.

## First run

```
actl web serve --setup
```

Open the link it prints (it starts with your public URL) and add a passkey, or a password with an authenticator code.
Or set the password on the host first: `actl web login add password --totp`.

## HSTS

The program sends no `Strict-Transport-Security` header: it would bind every port of that host name, for as long as it
says, to HTTPS. If that suits your machine, add it at the proxy.

## Check

```
actl doctor --exposure
```

```
ok    listen    unix:/home/alice/.local/state/agentctl-core/run/proxy.sock: class public, trust proxy, no TLS
ok    url       https://agents.example.com
ok    class     public (public URL: public)
ok    methods   0 passkeys, password with code, 0 identities, 0 single sign-on, 0 paired devices
ok    start     the server may start
ok    socket    /home/alice/.local/state/agentctl-core/run/proxy.sock is made at the start
```

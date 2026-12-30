# Over Tailscale

Devices of your tailnet reach the server over HTTPS, and the Tailscale users you list sign in without a code. Being on
the tailnet is not enough: only listed users get in.

Tailscale must have HTTPS certificates turned on for your tailnet. In the examples the machine is
`box1.<tailnet>.ts.net`: put your tailnet's name in place of `<tailnet>`.

The `tailscale` commands on this page were not run while it was written, and the whole path with a real Tailscale daemon
has not been tried.

## With `tailscale serve` (recommended)

In `~/.config/agentctl-core/config.toml`:

```toml
[web]
public_url = "https://box1.<tailnet>.ts.net"

[[web.listen]]
address = "127.0.0.1:8790"

[[web.listen]]
address = "unix:/home/alice/.local/state/agentctl-core/run/ts.sock"
trust = "tailscale"
```

List yourself, start the server, and point `tailscale serve` at the socket:

```
actl web login add tailscale --me
actl web serve
tailscale serve --bg --https=443 unix:/home/alice/.local/state/agentctl-core/run/ts.sock
```

The first time a machine signs in, the page asks you to confirm it: run `actl web pair` on the server and type the code
(or use a passkey, or a password with its authenticator code). Later that machine signs in by itself. The devices page
lists the confirmed machines and forgets one; so does `actl web login forget tailscale HINT`. Without the question, any
program on any machine of a listed user could sign in, agents included. If you want that, set this and restart:

```toml
[login.tailscale]
confirm_new_machines = false
```

The code from `actl web pair` always signs a browser in, so you cannot lock yourself out.

The socket is readable by you alone. The Tailscale daemon normally runs as root and can still connect. If yours runs as
another user, give that user's id in `peers = [...]` and a group it belongs to in `group = "..."`. Your own user id is
refused there, because every agent runs as you: a process of yours that writes Tailscale headers into the socket is
treated like any other visitor. A browser on this machine itself is not signed in by Tailscale either, for the same
reason; pair it with `actl web pair`. On macOS the server cannot see who connects to a socket, so use the direct way below.

## Without `tailscale serve`

The server can listen on the machine's own Tailscale address (`tailscale ip` shows it) with a certificate from
`tailscale cert box1.<tailnet>.ts.net`:

```toml
[web]
public_url = "https://box1.<tailnet>.ts.net:8790"

[[web.listen]]
address = "TAILSCALE-IP:8790"
trust = "tailscale"
tls_cert = "/home/alice/certs/box1.<tailnet>.ts.net.crt"
tls_key = "/home/alice/certs/box1.<tailnet>.ts.net.key"
```

Here the server asks the daemon who is at the other end of each connection and reads no header. A browser on the same
machine cannot sign in this way; use `localhost` there. Certificates from Tailscale expire: fetch a new one and restart
the server before they do.

## What is refused

- Machines with tags: they belong to no person.
- Requests that came through `tailscale funnel`, on every listener. Funnel would open the server to the internet.
- Users who are not listed, including users of a machine shared with your tailnet.

A device that signed in with Tailscale and is then signed out from another device stays blocked, with every other browser on
that machine that signed in the same way, until you allow it again
(on the devices page, or `actl web login unblock tailscale HINT`; `actl web login list` shows the hint).

## Confirming changes

Signing in with Tailscale does not prove that a person is at the keyboard. Before a change to devices or sign-in methods
the page asks you to confirm: with a passkey or password if you have one, or with a code from the host:

```
actl web login code
```

## Check

```
actl doctor --exposure
```

With `tailscale serve` and yourself listed (this output was made with a stand-in for the `tailscale` command):

```
ok    listen    127.0.0.1:8790: class local, trust none, no TLS
ok    listen    unix:/home/alice/.local/state/agentctl-core/run/ts.sock: class tailnet, trust tailscale, no TLS
ok    url       https://box1.<tailnet>.ts.net
ok    class     tailnet (public URL: tailnet)
ok    methods   0 passkeys, password none, 1 identities, 0 single sign-on, 0 paired devices
ok    start     the server may start
ok    tailscale  `tailscale status` works
ok    socket    /home/alice/.local/state/agentctl-core/run/ts.sock is made at the start
```

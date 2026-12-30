# Reaching the web page

The web page controls programs that run with your rights. Decide how far it should reach, then follow one recipe. With
no configuration it is reached from this computer only.

| Recipe | Who can reach the server | Class | It starts once you have |
|---|---|---|---|
| [This computer](localhost.md) | you, on this computer | Only this computer | nothing more |
| [SSH forward](ssh-forward.md) | whoever can log in over SSH | Only this computer | nothing more |
| [Tailscale](tailscale.md) | devices of your tailnet | Your tailnet | a listed Tailscale user, a passkey or a paired device |
| [Home network](home-network.md) | devices of your local network | Your local network, or the internet if you give it a name | a password or a paired device; with a name, as for the internet |
| [Reverse proxy](reverse-proxy.md) | anyone, through your own domain | The internet | a passkey, or a password with an authenticator code |
| [Cloudflare Tunnel](cloudflare-tunnel.md) | anyone, through Cloudflare | The internet | a passkey, or a password with an authenticator code |

The class follows from the addresses the server listens on and from `web.public_url`; the most exposed one counts. A
DNS name in `web.public_url` counts as the internet, unless it is a Tailscale name. The server checks it at every
start. When the sign-in methods do not fit, it does not listen at all: it says what is wrong and what to do, and exits
with status 2. A passkey counts only when it was made for the host name in `web.public_url`. Paired devices never
count for the internet.

A change to `web.listen`, `web.public_url` or `web.insecure_lan` takes effect at the next start. These keys are read
from `~/.config/orberad/config.toml` (and `config.d/`) only. A `[[web.listen]]` table replaces the default
listener on `127.0.0.1:8790`, so write that one too if you still want it.

## Sign-in methods

- **Pairing** always works: `orberad web pair` prints a code and a link that work once, for 5 minutes. It is the first
  way in and the way back when anything else is lost.
- **Passkeys** are added on the web page. They need HTTPS or `localhost`, and a name rather than an IP address.
- **A password**, with an authenticator code if you wish (required on the internet): `orberad web login add password --totp`.
- **Tailscale** signs in the users you list: `orberad web login add tailscale --me`.

`orberad web login list` shows what is set, `orberad web login remove password` (or `totp`, `passkey ID`, `identity ...`) takes a method away. Removing the last method that the
server needs is refused.

## What plain HTTP cannot do

Without HTTPS a browser has no passkeys, the password is off, and everything can be read and changed by others on the
network. Plain HTTP is possible only on a local network, when you ask for it (`insecure_lan`); see
[home-network.md](home-network.md). The server never accepts it for the tailnet or the internet.

## The first sign-in method on a server without a screen

`orberad web serve --setup` starts a server that only lets one browser add the first method. It prints a code and a link,
ends after 15 minutes, and goes on as a normal server once the method is added. It works when the server listens only on
unix sockets and loopback addresses.

## Checking

```
orberad doctor --exposure
```

prints each listener, the class, the sign-in methods and whether the server may start. Every recipe ends with it.

# Security

## Reporting a problem

Open a private security advisory on the project's forge. Please do not report a vulnerability in a public issue.

## The boundary

The program controls agents that run commands with your rights, so treat access to it as access to your account.

The server has four classes of exposure: only this computer, your tailnet, your local network, and the internet. The
class follows from the addresses it listens on and from `web.public_url`. It refuses to start when the sign-in methods
set up do not fit the class, or when plain HTTP would reach further than allowed, and it says what to do.
[docs/deploy](docs/deploy/README.md) has the recipes, and `orberad doctor` says whether the configuration may start.

| Class | What lets the server start | Plain HTTP |
|---|---|---|
| This computer | nothing more | allowed |
| Tailnet | a listed Tailscale user, a passkey or a paired device | refused |
| Local network | a passkey, a password, a listed identity or a paired device | only with `insecure_lan` |
| Internet | a passkey, a password with an authenticator code, or single sign-on by a plugin | refused |

A passkey counts only when it was made for the host name in `web.public_url`.

## Sign-in

Every method ends in a device session that you can list and end (`orberad web devices`, `orberad web revoke ID`, or the
devices page). Only hashes of session tokens are stored, in files only you can read. A method only proves who someone
is; the program alone decides whether that is you, and only listed identities count.

- **Pairing** is a code printed on the host that works once, for 5 minutes. It travels in the part of the link that is
  never sent to a server. 100 wrong codes in 5 minutes lock pairing for 15 minutes.
- **Passkeys** are bound to the site name, require the authenticator to verify you, and use each challenge once.
- **Passwords** are at least 12 characters, stored as scrypt hashes, and can ask for an authenticator code (required on
  the internet). A used code is not accepted again. Recovery codes work once each. After four wrong tries from one
  address (or one IPv6 `/64`) further tries wait 30 seconds, doubling up to an hour; more than 100 wrong tries in 10
  minutes slow every client for a minute. These delays hold back passwords only and are forgotten when the server
  restarts.
- **Tailscale** signs in listed users. The server asks the local daemon who is connecting and does not trust headers on
  their own. This proves which machine connects, not that a person sits at it: any program on another machine of a listed
  user, an agent there included, can sign in the same way. So the first sign-in from a machine has to be confirmed once,
  with a pairing code, a passkey, or a password with its authenticator code; after that the machine signs in by itself
  until you forget it on the devices page. Confirm only machines whose programs you trust that far. The machine the
  server runs on is refused; pair its browser.

A refused sign-in does not say why. Signing a device out from elsewhere also blocks a Tailscale device from coming back
until you allow it, and ends every other session of the same machine; signing yourself out does neither. For any other
method it ends that one session: whoever holds the passkey or knows the password can sign in again, so remove or change
that too when a device is lost.

Adding a device or changing sign-in methods asks you to confirm that it is you, with a passkey, a password or a code from
`orberad web login code`. So does signing out other devices
when a passkey or a password is set, except from the notice about a device that signed in within the last day. The proof
lasts 10 minutes. A Tailscale sign-in is never such a proof.

## Listeners that believe headers

- `trust = "none"` believes nothing: the client is the other end of the connection.
- `trust = "tailscale"` on a socket believes headers only from the Tailscale daemon's user, never from your own. On a
  Tailscale address it asks the daemon about the connection.
- `trust = "proxy"` over TCP needs the proxy's address and a secret. Over a unix socket the proof is that only you (and
  a group you name) can reach the socket. **It cannot tell the proxy from another process of yours, agents included**, or
  of a member of that group: such a process can claim any client address and any header the listener keeps. A plugin
  must not treat a proxy header as proof of more than that.

Browsers send the cookies of a host name to every port of it. On plain HTTP, another program that serves a page on
`localhost` can receive the session cookie of a browser that visits it.

A header that names the client or the user and appears twice is refused. Requests marked as coming through Tailscale
Funnel are refused everywhere. A request that changes something needs a same-origin `Origin`, and a signed-in one a CSRF
token; the `Host` header is checked against DNS rebinding.

## Plain HTTP

It is only for a local network and only when you set `insecure_lan`. Others on the network can read and change what you
send. Passkeys and passwords are off, pairing still works, and the session ends after 24 hours.

The program sends no `Strict-Transport-Security` header: it would hold for every port of the host name. A reverse proxy
may add it.

## What it does not defend against

Processes running as your own user, **the agents included**, can read the state directory, pair a browser, set a
password, or drive the command line and the terminals directly. Nothing here sandboxes an agent. The same holds for every
machine such a process can reach over `ssh` without you: a machine in the fleet trusts whoever may log in there. A
request that says a person of another machine sent it is believed only over ssh
([docs/hosts.md](docs/hosts.md#who-may-answer-from-another-machine)). That stops a request that only *states* a person;
it does not hold a program of the same user that changes core's files or settings, runs core's code changed or with an
environment of its own making, or uses the command line where no agent is seen.

Some actions are reserved for people: an agent may end only the agents it started, and cannot run `orberad web pair`,
`orberad web revoke ID`, `orberad web serve` with `--setup` or `--pair`, any of the `login` commands of `orberad web` except
`orberad web login list`, or `orberad answer`, `handoff`, `revive` and `hook install`. A server that an agent starts shows no
pairing code, except a fixture server in an `ORBERAD_HOME` without agents. A message that an agent sends with `orberad send`,
`orberad put` or the MCP tools names the agent as its sender. These rails are a guard against mistakes, not against a
hostile process.

When the program itself asks git about a directory, the repository's own configuration cannot run commands: its hooks,
content filters and file-system monitor are off, also when `orberad new --worktree` makes a worktree. Your own global
filters still work. Git that you or an agent run is not affected.

Plugins and the entries of `ORBERAD_CONTRIB` or `[plugins] extra` run as you, with full rights. Name only code you would run
yourself.

## Supported versions

None yet: there is no release.

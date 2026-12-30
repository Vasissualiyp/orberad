# On your home network

Devices in the same network reach the server directly. The server must listen on a local address (here `192.0.2.10`;
use your machine's own).

## With HTTPS (recommended)

You need a certificate that your devices trust: for example one from your own local certificate authority, whose root
certificate you install on each device. There are two ways, and they differ in what the server asks of you.

### By address

The certificate names the IP address. Leave `web.public_url` unset.

```toml
[[web.listen]]
address = "192.0.2.10:8790"
tls_cert = "/home/alice/certs/box1.pem"
tls_key = "/home/alice/certs/box1.key"
```

This is the class "Your local network". The server starts once you have a paired device or a password. Passkeys do not
work here, because they need a name.

```
orberad web login add password --totp
orberad web serve
```

Open `https://192.0.2.10:8790` on a device and sign in, or pair it with `orberad web pair`.

### By name

With a name your devices can resolve (here `box1.home.example`) passkeys work too:

```toml
[web]
public_url = "https://box1.home.example:8790"

[[web.listen]]
address = "192.0.2.10:8790"
tls_cert = "/home/alice/certs/box1.pem"
tls_key = "/home/alice/certs/box1.key"
```

The server cannot know that a name is reachable only at home, so it treats this as **the internet**: it starts only with
a passkey for that name, or a password with an authenticator code. Paired devices do not count. Set the password first,
then add a passkey on the devices page.

## Plain HTTP

Only if you accept what it means:

> Plain HTTP: anyone on this network can read what you send, and your sign-in lasts 24 hours. Only pairing works here.
> For passkeys and passwords, set up HTTPS.

```toml
[web]
insecure_lan = true

[[web.listen]]
address = "192.0.2.10:8790"
```

Others on the network can also change what you send, and so act as you. Pair with `orberad web pair`. The server needs a
paired device or a password before it starts here: pair one on `localhost` first, or set a password (which plain HTTP
pages will not offer). `insecure_lan` is refused when anything makes the server reachable from the internet.

## Check

By address, with a password with an authenticator code:

```
orberad doctor --exposure
```

```
ok    listen    192.0.2.10:8790: class lan, trust none, TLS
ok    url       web.public_url is not set
ok    class     lan (public URL: local)
ok    methods   0 passkeys, password with code, 0 identities, 0 single sign-on, 0 paired devices
ok    start     the server may start
```

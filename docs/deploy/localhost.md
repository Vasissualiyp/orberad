# This computer only

This is the default. No configuration is needed.

```
orberad web serve
```

It listens on `127.0.0.1:8790` and, while no device is paired, prints a pairing link. Open the link in a browser on the
same computer. `orberad web pair` makes another one.

Passkeys and passwords work on `localhost`. To use a passkey open `http://localhost:8790`, not the IP address: a passkey
needs a name. A password is set with `orberad web login add password`.

Programs of your own user, agents included, can read the state files and pair a browser; see
[SECURITY.md](../../SECURITY.md).

## Check

```
orberad doctor --exposure
```

```
ok    listen    127.0.0.1:8790: class local, trust none, no TLS
ok    url       web.public_url is not set
ok    class     local (public URL: local)
ok    methods   0 passkeys, password none, 0 identities, 0 single sign-on, 0 paired devices
ok    start     the server may start
```

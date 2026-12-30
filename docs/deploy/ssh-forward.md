# From another computer over SSH

The server stays on this computer only, and SSH carries your browser there. Nothing is configured on the server.

On the machine that runs the agents (here `box1`):

```
orberad web serve
```

On the computer you sit at:

```
ssh -N -L 8790:127.0.0.1:8790 alice@box1
```

Open `http://localhost:8790` there, then pair it with a link from `orberad web pair`, run on `box1`. Another local port
works too: `-L 9000:127.0.0.1:8790` and `http://localhost:9000`.

Passkeys made here belong to the name `localhost`, and count only for it. The SSH forward itself was not run while this
page was written.

## Check

On `box1`:

```
orberad doctor --exposure
```

The result is the same as for [this computer only](localhost.md#check).

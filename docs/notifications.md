# Notifications

The page at `/app/notifications` sets up what the device in your hand hears. Each paired device has its own settings.

## What arrives

| Kind | When |
|---|---|
| Needs permission | an agent waits at a permission prompt |
| Asked a question | an agent asked you something |
| Hit an error | an agent stopped on an error |
| Finished | an agent finished and you have not looked |
| Handoff finished | a handoff reached its end |
| Hit a usage limit | off unless you turn it on |
| New device paired; a chat linked or unlinked, a wrong code in a chat | owner devices only |

Plugins can add kinds, each with its own switch.

While the app is open and focused on a device, that device gets a short notice in the page and no push. Another window
in front, a locked screen or a closed app means a push. Without push, the browser shows a notification from an open tab,
once, and none while you look at another tab of the app.

A push says who and where, not what: the agent's own words are added only if you turn on "Show message text on the lock
screen", and secrets are cut from them. It passes through the browser maker's push service (Google, Mozilla or Apple),
encrypted end to end.

**Buttons.** A notification opens the agent. A question also offers Reply where the platform has text input: the app
opens with your text in a sheet, and nothing is sent until you tap Send. Permission prompts are never answered from a
notification (a linked chat of a plugin can, where the owner allows it: contract 10.11). A "Finished" note offers Mark seen, and Mute 1 h where the system shows a third button (most show two).

**Quiet.** "Mute for 1 hour" and "Quiet hours" (in the device's own time zone) stop notes for that device. The test
button ignores them.

**The badge** of the installed app counts the agents that need you, where the system supports badges.

## Setting up the server

Push needs the `cryptography` package and HTTPS (or `localhost`) in the browser. Choose a way to reach the server over
HTTPS in [deploy/README.md](deploy/README.md). Set who the push services should contact about your server, because some
refuse a placeholder:

```toml
[notify]
subject = "mailto:alice@example.com"   # or an https URL; an https web.public_url is used when this is empty
```

`orberad notify devices` lists the devices and their state, `orberad notify test [DEVICE]` sends a test push.

To try it without a phone: `ORBERAD_PUSH_LOOPBACK=1` lets the server send to a fake push service on this machine
(`orberad.testing.fakepush`), for tests only.

## Trying it on a phone

Work through this once after setting up. A **fake agent** raises every kind at no cost: `orberad new --kind fake --name try`
prints its reference, `REF` below. Keep the computer's browser closed or unfocused while you test, or a note may count
as seen there.

**Install and subscribe**

1. Open the server's HTTPS address on the phone. Android: Chrome, then the menu's "Install app" or the "Install as app"
   row on the Notifications page. iPhone and iPad (iOS 16.4 or later): Safari, Share, **Add to Home Screen**, and open
   it from the home screen.
2. Pair it: run `orberad web pair` on the server. On iOS, type the code on the login page **inside the installed app**
   (the link would pair Safari, which keeps its cookies apart).
3. Open Notifications, "Turn on for this device", allow when asked. The status reads "On for this device."
4. "Send a test": the page says "Sent (201)." and a notification arrives. Lock the phone and send one with
   `orberad notify test`: it arrives on the lock screen.

**Each kind** — lock the phone (or leave the app), then one command at a time, waiting half a minute between:

```
orberad send REF '/ask Deploy now?|Yes|No'   # "try asked a question", with Open and Reply
orberad send REF '/perm Bash'                # "try needs permission", with Open only
orberad send REF '/fail'                     # "try hit an error"
orberad send REF '/slow 20'                  # "try finished" after 20 s, with Open and Mark seen
orberad send REF '/limit'                    # nothing, unless "Hit a usage limit" is switched on
```

Pairing one more browser sends "New device paired". Answer each prompt in the app before the next command. Then check:

- Tapping a note opens that agent's chat, or the chat beside your list when the workspaces page is open.
- Reply on the question: the text waits in a sheet; Cancel sends nothing; Send sends it.
- "Show message text on the lock screen" on: the next question shows its first words. Turn it off again if others see
  your screen.
- A kind switched off stays silent.
- The app icon's badge shows the number of agents that need you, and clears when none does. Some Android launchers
  show a dot, or nothing.

**Presence.** Keep the app open and in front and run a command: a notice appears in the page and no push. Switch to
another app, or lock the screen: the next one is pushed. If the phone froze the app without a word, the server notices
within 90 seconds.

**Quiet hours.** Set them around the present time and run a command: nothing arrives, and the page says "Quiet now.".
"Send a test" still works. Turn them off. "Mute for 1 hour" behaves the same; "Unmute" ends it.

**Revoke.** Sign the phone out on the computer (the Devices page, or `orberad web devices` and `orberad web revoke ID`). Run
a command: the phone gets nothing, `orberad notify devices` no longer lists it, and the app asks to be paired again.

**iOS notes.** Notifications work only in the app on the home screen, not in a Safari tab. iOS shows no Reply field and
may not show the buttons. If nothing arrives, check Settings, Notifications for the app, and the Focus modes. Removing
the app from the home screen removes its subscription; add and pair it again.

Remove the fake agent with `orberad kill REF` when done.

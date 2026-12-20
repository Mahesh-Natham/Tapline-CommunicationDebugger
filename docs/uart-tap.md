# Tapline's UART capture workspace

## What this mode measures

Each USB adapter receives from exactly one existing TTL UART transmit wire. Tapline gives each input a fixed direction label, increments byte counts separately, and routes its chunks to a separate framer state. The adapters share the selected serial format. A stopped or unplugged source must not be interpreted as absence of activity on that wire. Read errors are reported; raw log entries retain their channel and host timestamp.

The server declines Send mode in UART Tap and both serial source objects refuse writes. This software guard is **not** electrical isolation: adapter TX, power and handshake pins must stay disconnected. Keep the controller and display wired directly to each other.

The event marker records the browser time when the marker form opens, not when the operator finishes naming the event. The event view reports nearby frames for each direction independently. Consider it a shortlist to inspect, not a transaction pairing engine. Gap-based framing is heuristic, especially through USB. Select an explicit framing rule once you know your message boundaries. If close ordering or measured latency matters, use a suitable logic analyzer with both lines on the same sample clock; the USB timestamp is not a scope measurement.

## Reviewing saved captures

Reopening a capture restores the framing recorded in its log, including the last rule applied while that capture was recording. This does not overwrite the project's saved default. **Start capture** uses the rule currently shown in the workspace, so review or change it before starting another recording. Old logs without a usable rule still open with the current framing.

## Layout

The top-level workspace follows a hardware console hierarchy: capture controls and state first, a dense traffic table next, then an analysis panel that retains the inspector and existing tools. Fine grid lines, muted surfaces, typed direction labels and monospaced payloads carry the detail. The two directions use different accents as a secondary cue, not the only cue. The mark action stays next to traffic rather than at the bottom of the application. The same controls stack at narrow widths. UI assets are local; no new runtime dependencies.

## Bench acceptance

1. Identify the exact connector type, logic voltage, ratings/reference, and serial format before wiring. Use isolated equipment if appropriate for the DUT.
2. Keep the original link intact and start a read-only capture. Confirm each labelled counter only rises when its assigned line receives bytes.
3. Capture idle traffic, mark the same display action several times, and compare both streams. Do not infer an actual request/reply match from the event window alone.
4. Stop and reopen the capture. Confirm both directions, the marker and raw payloads remain. Try unplugging one adapter on a safe test fixture and verify the warning and remaining channel behaviour.
5. For precise timing, repeat on a common-clock instrument. Do not use the host delta to sign off a timing limit.

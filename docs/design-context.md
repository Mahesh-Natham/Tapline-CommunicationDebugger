# Tapline design context: event-first bench

**Finished outcome:** while two RX-only adapters are logging, mark a physical HMI action. Both transmit directions appear around that action in one workspace. Selecting a frame exposes its actual byte data without a modal. Start and Stop remain obvious, and analysis remains distinct from active transmission.

**Research before execution:**
- [Saleae Logic 2](https://www.saleae.com/support/logic-software/viewing-and-analyzing-data/data-table-and-terminal): time and captured data are the main context, not decorative summary cards.
- [Wireshark](https://www.wireshark.org/docs/wsug_html_chunked/ChUsePacketListPaneSection.html): a selected packet leads directly to its bytes and details.

**Interview decisions (Dec 19):** Mahesh rejected the earlier generic dashboard. He chose to prioritize *two directions around the press*, then accepted the recommendation to combine a clean capture surface with a compact raw-hex inspector. Keep the modes and protocol tools, but do not make settings or branding the main event. Desktop bench use leads; narrow widths stack.

**Do not repeat:** large header and repeated bands before the traffic, colored KPI cards as decor, or a modal that disconnects the event from its packet. Do not fake an oscillogram from USB timing. Each trace tick is the timestamp at which a framed record started arriving to the host; buffering and framing can shift it. A nearby frame is not proof of a reply.

**Acceptance:** mark a synthetic action; select both labeled lanes by keyboard or pointer; open exact hex; change the time window; stop and reopen the session; keep RX-only enforced. Compare at desktop and narrow widths. Save what was accepted or rejected and why in this file for future revisions.

## Accepted Wire Map

The two palette-only studies (Graphite and Paper Bench) were rejected as too generic. Mahesh approved the original Wire Map study on Dec 19: the marked event is the headline, a display and controller sit at opposite ends of two explicitly labeled UART paths, and the exact bytes open below the map. The device art is schematic, not a photo or a claim about a real board. Adapter names are from the running or saved capture, never unapplied settings.

The wire positions are categorical, not a time scale. The featured packet on each wire defaults to the first visible packet at or after the mark (or the closest preceding packet if none follows); opening another packet in that direction takes its place. All frames returned by the event view remain selectable, and Timeline remains available for relative host arrival times. Capture controls collapse while a passive tap runs, with Settings to reopen them. The RX-only gate and ordinary traffic list are unchanged.

## Laptop layout (Dec 20)

Mahesh found the previous screen crude, with wasted space on 14 and 16 inch laptops, and chose a full new look in a light, crisp style. Source and serial settings, mode and Start share one command bar. Framing sits with the traffic list it cuts; capture status and exports sit in the bottom status bar. The Wire Map is a slim strip above the traffic, and the analysis tools use a full-height panel on the right. Green is the only interface accent; red and blue are reserved for the display and controller directions. Check changes at 1280x600 and 1536x730: the page must not scroll and traffic rows must stay visible.

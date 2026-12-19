# Tapline design context: event-first bench

**Finished outcome:** while two RX-only adapters are logging, mark a physical HMI action. Both transmit directions appear around that action in one workspace. Selecting a frame exposes its actual byte data without a modal. Start and Stop remain obvious, and analysis remains distinct from active transmission.

**Research before execution:**
- [Saleae Logic 2](https://www.saleae.com/support/logic-software/viewing-and-analyzing-data/data-table-and-terminal): time and captured data are the main context, not decorative summary cards.
- [Wireshark](https://www.wireshark.org/docs/wsug_html_chunked/ChUsePacketListPaneSection.html): a selected packet leads directly to its bytes and details.

**Interview decisions (Dec 19):** Mahesh rejected the earlier generic dashboard. He chose to prioritize *two directions around the press*, then accepted the recommendation to combine a clean capture surface with a compact raw-hex inspector. Keep the modes and protocol tools, but do not make settings or branding the main event. Desktop bench use leads; narrow widths stack.

**Do not repeat:** large header and repeated bands before the traffic, colored KPI cards as decor, or a modal that disconnects the event from its packet. Do not fake an oscillogram from USB timing. Each trace tick is the timestamp at which a framed record started arriving to the host; buffering and framing can shift it. A nearby frame is not proof of a reply.

**Acceptance:** mark a synthetic action; select both labeled lanes by keyboard or pointer; open exact hex; change the time window; stop and reopen the session; keep RX-only enforced. Compare at desktop and narrow widths. Save what was accepted or rejected and why in this file for future revisions.

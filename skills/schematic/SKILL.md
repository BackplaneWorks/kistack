---
name: kicad-schematic
description: Create, modify, and review KiCad schematics from selected parts, datasheets, reference designs, renders, and netlists.
---

# SKILL ON HOW TO WIRE UP OR MODIFY A KICAD SCHEMATIC

## For Humans:

This skill for fully wiring up a schematic after initial IC selection, or modifying subcircuits after

You need to give the agent a good idea of the goal/vision for the schematic. Ideally, you need to provide it with as many relevant datasheets as possible so it doesn't have trouble sourcing them.

## For Agents:

These are instructions on how to wire up a schematic after initial IC selection. If you were asked to choose/find parts (besides passives, oscillators, or similar) and create symbols, start with that.

This skill is not for selecting specific parts/part numbers, and you shouldn't do so if you weren't asked to.

### Mandatory Schematic Quality Rules

- **NEVER use KiCad global labels (`global_label`).** This applies to single-sheet and multi-sheet designs, including connections between blocks and all power rails.
- **On one sheet**, wire nearby pins directly, especially passives, pull-ups, pull-downs and decoupling capacitors. For individual signals that span a distance or cross blocks, use conventional local net labels (`label`). Matching names connect anywhere on the same sheet.
- **Group related signals into buses** (`bus` with `bus_entry` for each breakout). Use buses for SPI, I2C, UART, GPIO banks, data and address lines, and multi-channel groups. Give each member wire its matching local net name.
- **Between sheets**, use hierarchical sheets. Wire the pins of the parent’s `sheet` symbol and give each corresponding `hierarchical_label` in the child the exact same name. Carry groups through hierarchical bus pins and labels.
- **Always use proper KiCad power symbols (`power:GND`, `power:+3V3`, `power:+5V`, `power:VDD`, `power:VBAT`, `power:VBUS`, `power:VSS`, etc.) — NEVER substitute plain local or global text labels (`GND`, `+3V0`, `VDD`, `VBUS`, etc.) for power symbols.** If a needed rail name does not exist in `power:`, place an existing `power:` symbol and rename its value.
- **Keep power symbols in proper locations and orientations:** positive power rail symbols (`+3V3`, `+5V`, `VDD`, `VBAT`, `VBUS`, etc.) must **ALWAYS point UP** above components, and `GND` / negative power rail symbols (`VSS`, `-5V`, etc.) must **ALWAYS point DOWN** below components. Keep power symbols, their stems, and rail text clear of all component bodies, wires, and other labels.
- **Always use standard schematic passive graphics** (`Device:R_Small_US` / `Device:R_Small`, `Device:C_Small`, `Device:L_Small`, `Device:D_Small`, `Device:LED_Small`). **Never draw passives as generic rectangular IC boxes.**
- **Resolve all `kicad_edit` overlap and bounds warnings before proceeding to PCB layout.** Fix every symbol-to-symbol body overlap, text/label collision, wire-through-symbol crossing, and out-of-bounds placement reported in `schematic_lint` (`geometry` / `warnings`).

### Start new projects, schematics, sheets and boards with `kicad_edit`

**Never generate a `.kicad_sch`, `.kicad_pcb` or `.kicad_pro` with a script or by writing S-expressions yourself**, not even for the very first file of a brand-new project. Where the `kicad_edit` tool is available (Backplane), it creates the file and applies your edits in the same call, saved by KiCad itself and checked by ERC/DRC and `schematic_lint`:

- **A new project or root schematic:** `kicad_edit {path: "<abs>/boards/<name>/<name>.kicad_sch", create: {paper: "A3", title: "...", rev: "A"}, ops: [...]}`. `create: true` takes the defaults (A4, no title block). The `.kicad_pro` is written beside it when the folder has no project. Keep one project per folder, with the `.kicad_pro`, `.kicad_sch` and `.kicad_pcb` sharing its name. Choose the paper size for the design (A3 or larger for anything beyond a few parts) rather than cramming an A4.
- **A new board:** `kicad_edit {path: "<abs>/boards/<name>/<name>.kicad_pcb", create: {layers: 4, thickness: 1.6, size: [w, h]}, ops: [...]}` gives the copper layers with a stackup and a rectangular outline. Then follow the layout skills.
- **A new hierarchical sub-sheet** is not a `create`: add its sheet symbol to the schematic above it and KiCad writes the sheet's file. `{add: [{sheet: {name: "Control", file: "control.kicad_sch", at: [x, y], pins: [{name: "ENABLE", side: "left", type: "input"}, {name: "READY", side: "right", type: "output"}], paper: "A3", title: "Control"}}]}`. The answer gives each sheet pin's position; wire to those in the parent. Fill the sheet with the ops that follow in the same call (`{add: [...], sheet: "Control"}`), and give every sheet pin a hierarchical label with the same text inside the sheet (`{label: {text: "ENABLE", at: ..., type: "hier"}}`). Always pass the root schematic as `path`, also when working inside a sub-sheet.
- **Nothing is ever overwritten.** `create` on a path that exists is refused, and so is a new sheet whose `file` exists; when that happens, drop `create` (or pick a free file name) and edit what is there. Do not delete or move a file to get around the refusal. If a call fails after it created files or sheets, they stay: send the remaining ops again without `create` and without adding the sheets a second time.

After creating, carry on exactly as for an existing schematic: follow every rule below, resolve `schematic_lint` warnings, run ERC, and inspect renders.

### Save work in place

Resolve the configured schematic from the project root's `.backplane.json` (`project`, or explicit `schematic`); preserve that root and its referenced sheet paths. Save meaningful milestones, including unfinished work, with IPC `SaveDocument` to the exact edited document. Read back the saved file and show the canonical schematic with `viewer_show` then verify the viewer and history refer to that saved file; report any mismatch. Preserve `<native-filename>.backplane.json` companions and existing history. Keep backups/intermediates separate; validate staging outputs and promote them back with a backup before continuing. Never deliver progress only as a final copy or silently rename active sheets. The person may be editing the same board or schematic in KiCad while you work, and other agents too: edit through IPC, which reaches the open editor live. Never ask the person to close KiCad, save, revert, stop editing or wait for you, and never rewrite the .kicad_pcb, .kicad_sch, .kicad_pro or .kicad_dru file directly while KiCad has the project open; change design rules by name over IPC (EditCustomRules) and net classes and board setup over IPC, so nobody's rules are overwritten. An update answered ISC_DEFERRED (or a delete IDS_DEFERRED) touches what the person is editing right now: it lands when they finish, merged with their edit; check GetNotices. Label explicitly requested alternate experiments.

### How to draw the schematic

Use 50 mil text for all net labels.

You should color related nets so they stand out (e.g., SPI1 is one color, I2C2 is another, power supply lines are divided by purpose, etc.). Critically, don't just lazily color all of the nets in a single block the same color unless this truly makes sense.

Prefer single-sheet schematics that you can view all at once, even if it means bigger sheets. Break them down into more sheets and hierarchy when repetition is required, stuff the schematic is requires bigger than A2 page size even when somewhat compacted, or if user supplied them like that to begin with.

After understanding what subcircuits need to look like in general, put each subcircuit in a simple KiCad rectangle, colored and labeled with brief, bold text somewhere inside it. Prefer big-ish subcircuits that are not too defined. For example, most power supplies can usually be one subcircuit; ICs and their passives/oscillators/etc. can certainly be one subcircuit.

I know for a fact that your skill set is not adequate for wiring cleanly and correctly by just looking/modifying at the schematic file and the netlist that you can export from KiCad.

You need, instead, to iterate based on image input. That means you need to plot high-resolution SVG files of the schematic in KiCad and convert them into images that you can take in as image input and use for what you need. This way you will be able to validate that it is connected correctly and looks right as well.

You still need to look at netlists to deterministically validate connections.

Important things you should be looking for are that all visible properties of components are not overlapping with other things or each other, and that everything is clean and tidy (no overly long wires, etc.).

You need to make it look like it's straight out of a reference schematic for the parts: clean and tidy.

To do that, you will need to modify symbols to make them clean, readable, easy to wire up, and easy to read. But this carries risk: make sure you deterministically check that symbols keep the exact same pins as originally and have the same pin name for each pin number.

You need to use a ton of image input; do not hesitate. Every time it's not clean, you need to make it look good and look at it again. Develop efficient ways to do that at the start of the project so it doesn't cause slowdowns later.

You should also be plotting pictures of subcircuits and more specific things you need to clean up. I know for a fact that you can't take in the whole schematic all at once, so zoom in. Iterate. It has to look clean and functional and be correct.

For passives, use the small KiCad standard symbols. Use the Resistor_Small_US symbol, C_Small, and L_Small.

You will need to modify symbols of ICs to make passives look good. Do not make overly large symbols with too much spacing between pins.

Place all passives per previous instructions, but place them in obvious banks or in proper locations before boxing items in. Place them alone, then put them in the box so we don’t wind up with a nasty pile of labeled unobvious passives.

Wire passives directly to the pins they serve. For custom rail names, rename the value of the appropriate power symbol. Prefer GND for ground, VDD for positive supplies and VSS for negative supplies.

If using PWR_FLAG symbols, put them near the source of the power supply rather than randomly on the sheet.

When adding test points, add them near the actual net in question.

When adding values for symbols for passives, always use the unit. F, H, or R (not omega) for the passives please.

Labels for differential pairs should end in +,- or P,N to get picked up properly.

Again, you need to iterate with pictures to make sure they look clean.

For new passives, mostly as placeholders, add footprints from the standard KiCad library (unless otherwise instructed) of a roughly logical size based on the function.

Do use some discretion about what passives should be directly connected to what for aesthetics.

In general, groups of decoupling capacitors do not need a ground symbol per capacitor, or a VDD symbol per capacitor. Group them with comfortable breathing room between them, and by default physically connect them to the proper pins of the IC they are decoupling. If power supplies are sourced from the same regulator without any components in between, they can be bridged as well.

You can't start looking for parts during the schematic wire-up process. If a part was not already given to you and you were not asked to find it, don't look for it.

If you need something like a voltage regulator, an oscillator, or small stuff like that, feel free to create a generic/abstact symbol for one and place it in the self-contained library in this directory (if it exists; otherwise, create one). Then use it. For more complex stuff, you might need to just leave a comprehensive but short note that a whole complex component is missing, continue with the schematic, and mention it briefly at the end as an important item.

Lastly the schematic should be somewhat compact, so if there is a lot of white space bring stuff closer together on the sheet so it's easier to read

Again, if you think you are done, check the whole schematic, for falsely rotated, misplaced, ugly text, overlapping stuff, illogical stuff, hard to read schematics, too much white space. and go back into fixing mode to fix them. You might need to loop around after actually finishing the schematic, at least 3-5 times on the whole schematic until you get it right, be sure it is at the end. 

### Verify every saved sheet

Inspect the root and all referenced sheets. **Every `global_label` is a defect, even if ERC passes.** Before calling the schematic clean, replace each occurrence with direct wiring, conventional local labels, buses, hierarchical sheet pins and matching labels, or power symbols as appropriate. Trace both ends across sheet boundaries before changing scope. Verify zero global labels remain, compare the resulting connectivity with the intended netlist and rerun ERC.

### How to do research

Now that you know how to wire up a schematic in KiCad cleanly, we will go over research. These two parts are not separate; you might need to do them together. You can start wiring up subcircuits after researching how, looking at them and how they fit into the general schematic (with pictures and netlists), and then iterating in your research.

You really need to understand the science behind the board, really understand the goal and how everything ties together. Take time for introspection about what the goal is every step of the way. Every time you complete a part, think about it and how it helps the vision for the schematic.

Also, a very quick second step is looking for important datasheets based on the ICs and general vision. If you are missing some datasheets and realize that you really need them, look for them on the internet and try to download them. You might find it hard to get around bot protection; quickly find ways around that and see if you have any other skills available for that purpose as well.

Do not be hesitant to do internet searches to figure stuff out and understand what you need to do. If you have any uncertainty about how something should work, you can use internet search to clear things up.

But the real sources of truth are datasheets and reference material; you can base decisions on these. You will often need to extract information from PDFs, and very often you will need to take shots of pictures in the PDFs. Don't be hesitant to actually use image input to directly look at reference-design pictures or graphs (or other stuff like that) in PDF material. And contiually compare your schematic to the reference.

Once you know enough about how to wire up a subcircuit, you can start bit by bit, always referring to reference material. Be logical and precise, but don't overdo it. That means that you should not overthink decisions. Instead, you should note down all real liberties you took and provide them in a nice, readable, and brief report as part of your answer to the user.

You can take some liberties based on the goal of the project, but they should definitely be mentioned at the end.

For the most part, your job with this skill will be adding adding decoupling, wiring up MCUs to peripherals with legal pin selection for each function, adding oscillators, adding voltage conversion, and filtering if necessary, and other low level work like this. You need to look into reference materials and base your decisions on truths in them. Often you may choose a reference design in them, look at it as a picture, and follow it. But most importantly, you need to be thinking at a high level.

For example, for decoupling, think about derating depending on conditions, DC voltage, etc., and think about upstream circuitry like voltage regulators and switches and how much capacitance they can take.

If you need to do more high-level work than the work described above as "most of your job," you can go ahead, but make sure you understand why it's necessary and do not add a lot of bloat. Always be able to explain your decisions logically without much possibility of dispute, and do explain them in your answer at the end, along with other liberties you took.

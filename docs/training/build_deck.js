// Bonnesante Medicals -- staff training deck on stores, materials, products,
// equipment and the supervisor's inventory reconciliation routine.
//
// Grounded in the live system: 17 finished products, 67 raw materials,
// 7 stores, 16 machines, and the three things the records actually say today.

const pptxgen = require("pptxgenjs");

const THEME = {
  name: "Bonnesante Stores",
  headFontFace: "Cambria",
  bodyFontFace: "Calibri",
  colors: {
    dk1: "10282C", lt1: "FFFFFF",
    dk2: "0E4F58", lt2: "EDF4F4",
    accent1: "0E7C86",  // teal -- the dominant tone
    accent2: "3F9E7C",  // green -- correct, allowed, go
    accent3: "D98324",  // amber -- check, caution
    accent4: "A8322A",  // clay red -- stop, never
    accent5: "5B7B8A",  // slate -- supporting detail
    accent6: "9FC4BC",  // pale -- fills
    hlink: "0E7C86", folHlink: "5B7B8A",
  },
};

const pres = new pptxgen();
pres.layout = "LAYOUT_WIDE";            // 13.3 x 7.5 -- set BEFORE any slide
pres.theme = { headFontFace: THEME.headFontFace, bodyFontFace: THEME.bodyFontFace };
pres.author = "Bonnesante Medicals";
pres.company = "Bonnesante Medicals";
pres.title = "Stores, Materials and Equipment";

const C = pres.SchemeColor;
const W = 13.3, H = 7.5, M = 0.6;

// --- layouts --------------------------------------------------------------
pres.defineSlideMaster({
  title: "TITLE_DARK",
  background: { color: THEME.colors.dk2 },
  objects: [
    { text: { text: "Bonnesante Medicals", options: {
        x: M, y: H - 0.72, w: 6, h: 0.3, fontSize: 11,
        color: THEME.colors.accent6, isTextBox: true, margin: 0 } } },
  ],
});

pres.defineSlideMaster({
  title: "SECTION",
  background: { color: THEME.colors.dk1 },
  objects: [
    { placeholder: { options: {
        name: "title", type: "title", x: M, y: 2.9, w: W - 2 * M, h: 1.2,
        fontSize: 40, bold: true, color: "FFFFFF", valign: "middle",
        align: "left", margin: 0 } } },
    { placeholder: { options: {
        name: "body", type: "body", x: M, y: 4.1, w: W - 2 * M, h: 0.8,
        fontSize: 16, color: THEME.colors.accent6, valign: "top" } } },
  ],
});

pres.defineSlideMaster({
  title: "CONTENT",
  background: { color: "FFFFFF" },
  objects: [
    { placeholder: { options: {
        name: "title", type: "title", x: M, y: 0.45, w: W - 2 * M, h: 0.8,
        fontSize: 32, bold: true, color: THEME.colors.dk2, valign: "middle",
        align: "left", margin: 0 } } },
    { text: { text: "Bonnesante Medicals  ·  Stores, Materials and Equipment",
        options: { x: M, y: H - 0.45, w: 8, h: 0.28, fontSize: 9,
          color: THEME.colors.accent5, isTextBox: true, margin: 0 } } },
  ],
  slideNumber: { x: W - 0.9, y: H - 0.45, w: 0.4, h: 0.28, fontSize: 9,
                 color: THEME.colors.accent5 },
});

// --- helpers --------------------------------------------------------------
const esc = (s) => s;

function content(section, titleText) {
  const s = pres.addSlide({ masterName: "CONTENT", sectionTitle: section });
  s.addText(titleText, { placeholder: "title" });
  return s;
}

function sectionSlide(section, n, titleText, sub) {
  const s = pres.addSlide({ masterName: "SECTION", sectionTitle: section });
  s.addText(String(n).padStart(2, "0"), {
    x: M, y: 2.15, w: 2, h: 0.7, fontSize: 52, bold: true,
    color: THEME.colors.accent1, isTextBox: true, margin: 0,
    objectName: "section-number",
  });
  s.addText(titleText, { placeholder: "title" });
  s.addText(sub, { placeholder: "body" });
  return s;
}

// A numbered step chip with a heading and body text.
function stepRow(s, { x, y, w, n, head, body, tone }) {
  const col = tone || THEME.colors.accent1;
  s.addShape(pres.ShapeType.ellipse, {
    x, y, w: 0.46, h: 0.46, fill: { color: col },
    objectName: `step-${n}-dot`,
  });
  s.addText(String(n), {
    x, y, w: 0.46, h: 0.46, fontSize: 15, bold: true, color: "FFFFFF",
    align: "center", valign: "middle", isTextBox: true, margin: 0,
  });
  s.addText(head, {
    x: x + 0.64, y: y - 0.04, w: w - 0.64, h: 0.32, fontSize: 15, bold: true,
    color: THEME.colors.dk1, isTextBox: true, margin: 0,
  });
  s.addText(body, {
    x: x + 0.64, y: y + 0.28, w: w - 0.64, h: 0.62, fontSize: 12.5,
    color: THEME.colors.accent5, isTextBox: true, margin: 0,
  });
}

// A soft card. No edge stripes -- a tint and a shadow only.
function card(s, { x, y, w, h, fill, name }) {
  s.addShape(pres.ShapeType.roundRect, {
    x, y, w, h, rectRadius: 0.1,
    fill: { color: fill || THEME.colors.lt2 },
    line: { color: THEME.colors.lt2, width: 0 },
    shadow: { type: "outer", color: "7A8C8C", blur: 7, offset: 1,
              angle: 90, opacity: 0.18 },
    objectName: name,
  });
}

function statCard(s, { x, y, w, figure, label, note, tone }) {
  card(s, { x, y, w, h: 1.85, fill: THEME.colors.lt2, name: `stat-${label}` });
  s.addText(figure, {
    x: x + 0.22, y: y + 0.18, w: w - 0.44, h: 0.78, fontSize: 42, bold: true,
    color: tone || THEME.colors.accent1, isTextBox: true, margin: 0,
  });
  s.addText(label, {
    x: x + 0.22, y: y + 0.96, w: w - 0.44, h: 0.3, fontSize: 13.5, bold: true,
    color: THEME.colors.dk1, isTextBox: true, margin: 0,
  });
  s.addText(note, {
    x: x + 0.22, y: y + 1.26, w: w - 0.44, h: 0.48, fontSize: 11,
    color: THEME.colors.accent5, isTextBox: true, margin: 0,
  });
}

function bullets(s, items, opts) {
  const o = Object.assign({ x: M, y: 1.4, w: 6, h: 4.6, fontSize: 14.5 }, opts || {});
  s.addText(items.map((t, i) => ({
    text: t, options: { bullet: true, breakLine: i !== items.length - 1 },
  })), Object.assign({}, o, {
    color: THEME.colors.dk1, isTextBox: true, paraSpaceAfter: 9,
    lineSpacingMultiple: 1.05,
  }));
}

function ruleCard(s, { x, y, w, h, tone, head, body, name }) {
  card(s, { x, y, w, h, fill: THEME.colors.lt2, name });
  s.addShape(pres.ShapeType.ellipse, {
    x: x + 0.24, y: y + 0.24, w: 0.34, h: 0.34, fill: { color: tone },
    objectName: `${name}-dot`,
  });
  s.addText(head, {
    x: x + 0.7, y: y + 0.2, w: w - 0.94, h: 0.4, fontSize: 14.5, bold: true,
    color: THEME.colors.dk1, isTextBox: true, margin: 0, valign: "middle",
  });
  s.addText(body, {
    x: x + 0.24, y: y + 0.68, w: w - 0.48, h: h - 0.9, fontSize: 12,
    color: THEME.colors.accent5, isTextBox: true, margin: 0,
  });
}

// ===========================================================================
// 1. Title
// ===========================================================================
pres.addSection({ title: "Opening" });
{
  const s = pres.addSlide({ masterName: "TITLE_DARK", sectionTitle: "Opening" });
  s.addText("Stores, Materials and Equipment", {
    x: M, y: 2.25, w: W - 2 * M, h: 1.0, fontSize: 44, bold: true,
    color: "FFFFFF", isTextBox: true, margin: 0, objectName: "deck-title",
  });
  s.addText("How we keep, arrange, care for and count everything in this factory", {
    x: M, y: 3.3, w: 9.6, h: 0.5, fontSize: 18, color: THEME.colors.accent6,
    isTextBox: true, margin: 0,
  });
  s.addShape(pres.ShapeType.rect, {
    x: M, y: 4.15, w: 1.4, h: 0.035, fill: { color: THEME.colors.accent3 },
    objectName: "title-mark",
  });
  s.addText([
    { text: "Staff training", options: { bold: true, breakLine: true } },
    { text: "Raw materials  ·  Finished products  ·  Equipment and tools  ·  Inventory", options: {} },
  ], {
    x: M, y: 4.45, w: 9.6, h: 0.8, fontSize: 13, color: "FFFFFF",
    isTextBox: true, margin: 0,
  });
  s.addNotes("Welcome. This session is about four things: where stock lives, "
    + "how we look after it, how we count it, and how we keep the app saying "
    + "the same thing as the shelf. Everything in this deck is drawn from our "
    + "own system, not from a textbook.");
}

// ===========================================================================
// 2. What we hold
// ===========================================================================
pres.addSection({ title: "Why this matters" });
{
  const s = content("Why this matters", "What this factory holds");
  s.addText("Every one of these is money, and every one of them can be lost by poor storage, poor labelling or a count nobody wrote down.", {
    x: M, y: 1.22, w: W - 2 * M, h: 0.4, fontSize: 14, color: THEME.colors.accent5,
    isTextBox: true, margin: 0,
  });
  const w = 2.82, gap = 0.26;
  statCard(s, { x: M, y: 1.85, w, figure: "17", label: "Finished products",
    note: "Wound Clex, Hera gels, honey gauze, dressing packs, Coban" });
  statCard(s, { x: M + (w + gap), y: 1.85, w, figure: "67", label: "Raw materials",
    note: "Actives, waxes, gauze, bottles, pouches, cartons, labels" });
  statCard(s, { x: M + 2 * (w + gap), y: 1.85, w, figure: "16", label: "Machines",
    note: "Autoclave, tanks, sealers, mixer, heat guns, paste pump" });
  statCard(s, { x: M + 3 * (w + gap), y: 1.85, w, figure: "7", label: "Stores",
    note: "Factory, finished goods, sales, two damage stores, two distributors" });

  card(s, { x: M, y: 4.15, w: W - 2 * M, h: 2.0, fill: THEME.colors.lt2, name: "why-card" });
  s.addShape(pres.ShapeType.ellipse, {
    x: M + 0.3, y: 4.5, w: 0.42, h: 0.42, fill: { color: THEME.colors.accent3 },
    objectName: "why-dot",
  });
  s.addText("Why a wound-care factory is held to a higher standard", {
    x: M + 0.88, y: 4.46, w: 10.5, h: 0.46, fontSize: 17, bold: true,
    color: THEME.colors.dk1, isTextBox: true, margin: 0, valign: "middle",
  });
  s.addText("What we make goes onto open wounds. A contaminated dressing, an expired gel or a mixed-up batch does not cause a complaint — it causes an infection. That is why our storage rules are stricter than an ordinary warehouse, and why a batch number matters more here than a price does.", {
    x: M + 0.3, y: 5.05, w: W - 2 * M - 0.6, h: 1.0, fontSize: 14,
    color: THEME.colors.accent5, isTextBox: true, margin: 0,
  });
  s.addNotes("Ask the room: what is the oldest item you have seen on a shelf "
    + "here? Nobody should be able to answer confidently — and that is the "
    + "problem this training fixes.");
}

// ===========================================================================
// 3. What our records say today
// ===========================================================================
{
  const s = content("Why this matters", "What our records say today");
  s.addText("Read from the live system. These are not examples — they are us, this week.", {
    x: M, y: 1.22, w: W - 2 * M, h: 0.4, fontSize: 14, color: THEME.colors.accent5,
    isTextBox: true, margin: 0,
  });
  const w = 3.85, gap = 0.3;
  statCard(s, { x: M, y: 1.85, w, figure: "0", label: "Batches recorded",
    tone: THEME.colors.accent4,
    note: "No product carries a batch number, manufacture date or expiry in the app" });
  statCard(s, { x: M + (w + gap), y: 1.85, w, figure: "23", label: "Lines at or below zero",
    tone: THEME.colors.accent4,
    note: "Out of 56 lines in FACTORY WAREHOUSE — the shelf and the app disagree" });
  statCard(s, { x: M + 2 * (w + gap), y: 1.85, w, figure: "2", label: "Records, one material",
    tone: THEME.colors.accent3,
    note: "POVIDONE IODINE and Povidone-Iodine — two balances, neither correct" });

  card(s, { x: M, y: 4.15, w: W - 2 * M, h: 2.0, fill: "F7EDE2", name: "meaning" });
  s.addText("What this means in practice", {
    x: M + 0.3, y: 4.42, w: 10, h: 0.4, fontSize: 16.5, bold: true,
    color: THEME.colors.dk1, isTextBox: true, margin: 0,
  });
  s.addText([
    { text: "We cannot answer \"which batch did this customer receive?\" — so we could not run a recall today.", options: { bullet: true, breakLine: true } },
    { text: "We cannot pick by expiry, because no expiry date exists to pick by.", options: { bullet: true, breakLine: true } },
    { text: "A negative balance means stock left without being recorded. The goods moved; the paperwork did not.", options: { bullet: true } },
  ], {
    x: M + 0.3, y: 4.9, w: W - 2 * M - 0.6, h: 1.2, fontSize: 13.5,
    color: THEME.colors.dk1, isTextBox: true, margin: 0, paraSpaceAfter: 4,
  });
  s.addNotes("Be direct here and do not blame anyone. The app only recently "
    + "gained batch fields. The point is that from today, these three numbers "
    + "are the scoreboard: batches recorded should rise, negative lines should "
    + "fall to zero, duplicates should be merged.");
}

// ===========================================================================
// SECTION 1 -- the stores
// ===========================================================================
pres.addSection({ title: "The stores" });
sectionSlide("The stores", 1, "The seven stores",
  "What belongs where, and what must never be mixed")
  .addNotes("Segregation is the first discipline. Most stock errors begin as "
    + "a put-away into the wrong store.");

{
  const s = content("The stores", "Each store has one job");
  const rows = [
    ["FACTORY WAREHOUSE", "Raw materials and packaging awaiting production", THEME.colors.accent1],
    ["FACTORY FIN-PRODUCTS WARE HOUSE", "Finished goods released by production, before transfer", THEME.colors.accent1],
    ["SALES WAREHOUSE", "Finished goods available to sell and dispatch", THEME.colors.accent2],
    ["DAMAGED PRODUCT-FACTORY", "Damaged or rejected at the factory. Never dispatched", THEME.colors.accent4],
    ["DAMAGED PRODUCT-SALES", "Damaged in the field or returned unfit. Never re-sold", THEME.colors.accent4],
    ["Penacea Services Limited", "Distributor stock — ours on their premises", THEME.colors.accent5],
    ["Tripleluminance Resources", "Distributor stock — ours on their premises", THEME.colors.accent5],
  ];
  let y = 1.35;
  rows.forEach(([name, job, tone], i) => {
    card(s, { x: M, y, w: W - 2 * M, h: 0.68, fill: i % 2 ? "FFFFFF" : THEME.colors.lt2,
              name: `store-${i}` });
    s.addShape(pres.ShapeType.ellipse, {
      x: M + 0.22, y: y + 0.19, w: 0.3, h: 0.3, fill: { color: tone },
      objectName: `store-${i}-dot`,
    });
    s.addText(name, {
      x: M + 0.64, y: y + 0.07, w: 4.9, h: 0.54, fontSize: 13.5, bold: true,
      color: THEME.colors.dk1, isTextBox: true, margin: 0, valign: "middle",
    });
    s.addText(job, {
      x: M + 5.6, y: y + 0.07, w: W - 2 * M - 5.85, h: 0.54, fontSize: 12.5,
      color: THEME.colors.accent5, isTextBox: true, margin: 0, valign: "middle",
    });
    y += 0.73;
  });
  s.addNotes("Two stores currently hold no stock records at all: the finished "
    + "products warehouse and both damage stores. Either nothing is there, or "
    + "what is there has never been entered. Find out which.");
}

{
  const s = content("The stores", "Nothing moves without a record");
  s.addText("Stock does not move because somebody carried it. It moves because two people agreed, in the app, that it moved.", {
    x: M, y: 1.22, w: W - 2 * M, h: 0.4, fontSize: 14, color: THEME.colors.accent5,
    isTextBox: true, margin: 0,
  });
  const steps = [
    ["Raise the transfer", "The sending store records what is leaving, by item and quantity, before it is loaded."],
    ["Release it", "The person handing over is named. That name stays on the record."],
    ["Receive it", "The receiving store counts what arrived and confirms it — not what the paper says, what is in their hands."],
    ["Report the difference", "If the count differs, record it as damaged or short there and then. Never quietly accept a shortfall."],
  ];
  let y = 1.85;
  steps.forEach(([head, body], i) => {
    stepRow(s, { x: M, y, w: 6.0, n: i + 1, head, body });
    y += 1.12;
  });
  card(s, { x: 7.1, y: 1.85, w: W - M - 7.1, h: 4.1, fill: THEME.colors.lt2, name: "why-custody" });
  s.addText("Why we name people", {
    x: 7.4, y: 2.1, w: 5.0, h: 0.4, fontSize: 16, bold: true,
    color: THEME.colors.dk1, isTextBox: true, margin: 0,
  });
  s.addText("Not to catch anyone out. When 23 lines go negative, the only way to find the cause is to follow the movements back to a person who can remember the day.\n\nA movement with no name attached is a dead end. Three months later nobody can explain it, and the write-off becomes permanent.\n\nThe app records who released and who received, with the time. That is the chain that makes a count explainable.", {
    x: 7.4, y: 2.55, w: 5.0, h: 3.2, fontSize: 12.5, color: THEME.colors.accent5,
    isTextBox: true, margin: 0, lineSpacingMultiple: 1.1,
  });
}

// ===========================================================================
// SECTION 2 -- raw materials
// ===========================================================================
pres.addSection({ title: "Raw materials" });
sectionSlide("Raw materials", 2, "Raw materials",
  "Receiving, arrangement and care — 67 materials across actives, waxes, textiles and packaging");

{
  const s = content("Raw materials", "Five checks before anything is accepted");
  s.addText("If a delivery fails any one of these, it does not enter the store. It waits, labelled, until the supervisor decides.", {
    x: M, y: 1.22, w: W - 2 * M, h: 0.4, fontSize: 14, color: THEME.colors.accent5,
    isTextBox: true, margin: 0,
  });
  const checks = [
    ["Identity", "Is it what we ordered? Name, grade and supplier match the order — Povidone-Iodine is not the same as any iodine."],
    ["Quantity", "Count it. Weigh it if it is sold by weight. Do not sign for a figure you have not verified."],
    ["Condition", "Seals intact, no damp, no tears, no leaks, no pest damage, no swelling or crystallising."],
    ["Dates", "Manufacture and expiry recorded. A material with no expiry on the container is a material we cannot control."],
    ["Documents", "Supplier batch number and certificate where one applies. Write the supplier batch into the app — it is how a problem is traced back."],
  ];
  let y = 1.8;
  checks.forEach(([head, body], i) => {
    stepRow(s, { x: M, y, w: W - 2 * M - 0.2, n: i + 1, head, body,
                 tone: i === 4 ? THEME.colors.accent3 : THEME.colors.accent1 });
    y += 0.96;
  });
  s.addNotes("The identity check is not pedantry. Two records for Povidone "
    + "Iodine already exist in our system. That happened because somebody "
    + "typed a new name instead of finding the existing one.");
}

{
  const s = content("Raw materials", "Where it goes, and how it is marked");
  const left = [
    "One material, one place. If a material lives in two places, neither count is true.",
    "Label the location, not just the carton. A rack with no label is a rack somebody will guess at.",
    "Every container carries: material name, supplier batch, date received, expiry.",
    "Heavy and bulk at floor level. Light cartons high. Nothing stored above shoulder height that one person cannot lift down safely.",
    "Nothing on the floor. Pallets or racking, so sweeping and pest control can get underneath.",
    "Leave the aisle clear. A blocked aisle is how a count gets skipped.",
  ];
  bullets(s, left, { x: M, y: 1.4, w: 6.5, h: 4.4, fontSize: 14 });

  card(s, { x: 7.4, y: 1.4, w: W - M - 7.4, h: 2.15, fill: THEME.colors.lt2, name: "zone-card" });
  s.addText("Keep these apart", {
    x: 7.7, y: 1.62, w: 4.7, h: 0.35, fontSize: 15, bold: true,
    color: THEME.colors.dk1, isTextBox: true, margin: 0,
  });
  s.addText([
    { text: "Actives and chemicals — away from textiles and packaging", options: { bullet: true, breakLine: true } },
    { text: "Printed matter (labels, cartons) — dry, flat, away from solvent fumes", options: { bullet: true, breakLine: true } },
    { text: "Anything awaiting a decision — its own marked area, never the main rack", options: { bullet: true } },
  ], {
    x: 7.7, y: 2.0, w: 4.7, h: 1.4, fontSize: 12, color: THEME.colors.accent5,
    isTextBox: true, margin: 0, paraSpaceAfter: 5,
  });

  ruleCard(s, { x: 7.4, y: 3.75, w: W - M - 7.4, h: 2.05, tone: THEME.colors.accent4,
    head: "The rule that prevents most errors",
    body: "Before you create a new material in the app, search for it first. Two records for one material split the stock in half and hide the shortage in both. We already have this with Povidone-Iodine — do not add a third.",
    name: "dupe-rule" });
}

{
  const s = content("Raw materials", "The five enemies of stored goods");
  const enemies = [
    ["Heat", "Degrades actives, melts waxes, softens adhesives. Keep away from the autoclave, direct sun and the generator wall.", THEME.colors.accent4],
    ["Moisture", "Ruins gauze, cotton wool, cartons and labels. Damp cardboard collapses and contaminates what is inside it.", THEME.colors.accent1],
    ["Light", "Breaks down actives and discolours gels. Keep in closed containers or shaded racks.", THEME.colors.accent3],
    ["Contamination", "Dust, pests, spills and cross-contact. The single biggest risk to anything that touches a wound.", THEME.colors.accent4],
    ["Time", "Every material has a usable life. Nothing here improves by sitting longer.", THEME.colors.accent5],
  ];
  const w = 2.4, gap = 0.19;
  enemies.forEach(([name, body, tone], i) => {
    const x = M + i * (w + gap);
    card(s, { x, y: 1.5, w, h: 3.5, fill: THEME.colors.lt2, name: `enemy-${i}` });
    s.addShape(pres.ShapeType.ellipse, {
      x: x + 0.22, y: 1.72, w: 0.46, h: 0.46, fill: { color: tone },
      objectName: `enemy-${i}-dot`,
    });
    s.addText(name, {
      x: x + 0.22, y: 2.3, w: w - 0.44, h: 0.38, fontSize: 17, bold: true,
      color: THEME.colors.dk1, isTextBox: true, margin: 0,
    });
    s.addText(body, {
      x: x + 0.22, y: 2.72, w: w - 0.44, h: 2.1, fontSize: 12,
      color: THEME.colors.accent5, isTextBox: true, margin: 0,
      lineSpacingMultiple: 1.08,
    });
  });
  s.addText("Our climate works against us on four of these five. Enugu heat and humidity are not an excuse for a spoiled material — they are the reason the rules exist.", {
    x: M, y: 5.3, w: W - 2 * M, h: 0.5, fontSize: 13.5, italic: true,
    color: THEME.colors.dk2, isTextBox: true, margin: 0,
  });
}

{
  const s = content("Raw materials", "Four families, four ways of keeping them");
  const fams = [
    ["Waxes and bases", "Beeswax, Emmy wax, emulsifying wax, glycerine",
     "Cool and shaded. Keep containers closed — once contaminated, a base contaminates every batch made from it. Never return scooped material to the drum."],
    ["Actives and chemicals", "Actives 1–5, Povidone-Iodine, glacial acetic acid",
     "Locked or controlled area. Original labelled containers only. Acetic acid away from everything — it attacks metal and skin. Decant only with the right PPE."],
    ["Textiles and dressings", "Gauze roll, cotton wool roll, Astro-tape",
     "Dry, closed, off the floor. Humidity is the enemy. Once a roll is opened, date it — an opened roll has a shorter life than a sealed one."],
    ["Packaging and print", "Clex bottles, preforms, straws, spray heads, pouches, cartons, stickers",
     "Flat, dry, dust-free. Printed matter is controlled stock: a wrong or old label on a product is a recall, not a tidying-up job."],
  ];
  const w = 6.0, h = 2.0;
  fams.forEach(([name, items, care], i) => {
    const x = M + (i % 2) * (w + 0.42);
    const y = 1.42 + Math.floor(i / 2) * (h + 0.3);
    card(s, { x, y, w, h, fill: THEME.colors.lt2, name: `fam-${i}` });
    s.addText(name, {
      x: x + 0.26, y: y + 0.18, w: w - 0.52, h: 0.32, fontSize: 15.5, bold: true,
      color: THEME.colors.dk2, isTextBox: true, margin: 0,
    });
    s.addText(items, {
      x: x + 0.26, y: y + 0.5, w: w - 0.52, h: 0.28, fontSize: 11.5, italic: true,
      color: THEME.colors.accent1, isTextBox: true, margin: 0,
    });
    s.addText(care, {
      x: x + 0.26, y: y + 0.8, w: w - 0.52, h: 1.05, fontSize: 12,
      color: THEME.colors.accent5, isTextBox: true, margin: 0,
      lineSpacingMultiple: 1.08,
    });
  });
  s.addNotes("Glacial acetic acid is the one to stress. It is corrosive and it "
    + "burns. It must never sit beside gauze or packaging.");
}

// ===========================================================================
// SECTION 3 -- finished products
// ===========================================================================
pres.addSection({ title: "Finished products" });
sectionSlide("Finished products", 3, "Finished products",
  "Batches, expiry, and what may leave the building");

{
  const s = content("Finished products", "Every batch carries three facts");
  s.addText("Recorded at the moment production output is entered — not later, not from memory.", {
    x: M, y: 1.22, w: W - 2 * M, h: 0.4, fontSize: 14, color: THEME.colors.accent5,
    isTextBox: true, margin: 0,
  });
  const facts = [
    ["Batch number", "Which run it came from. Without it a recall cannot name a single customer."],
    ["Manufacture date", "When it was made. Fixes the start of its life."],
    ["Expiry date", "When it must not be used. Fixes the end."],
  ];
  const w = 3.85, gap = 0.3;
  facts.forEach(([name, body], i) => {
    const x = M + i * (w + gap);
    card(s, { x, y: 1.8, w, h: 1.95, fill: THEME.colors.lt2, name: `fact-${i}` });
    s.addText(name, {
      x: x + 0.26, y: y_(1.98), w: w - 0.52, h: 0.4, fontSize: 17, bold: true,
      color: THEME.colors.dk2, isTextBox: true, margin: 0,
    });
    s.addText(body, {
      x: x + 0.26, y: 2.45, w: w - 0.52, h: 1.1, fontSize: 12.5,
      color: THEME.colors.accent5, isTextBox: true, margin: 0,
    });
  });
  function y_(v) { return v; }

  card(s, { x: M, y: 4.0, w: W - 2 * M, h: 1.6, fill: "F7EDE2", name: "batch-flow" });
  s.addText("Where these three facts travel", {
    x: M + 0.3, y: 4.2, w: 10, h: 0.35, fontSize: 15, bold: true,
    color: THEME.colors.dk1, isTextBox: true, margin: 0,
  });
  s.addText("Production output  →  the batch record  →  the invoice line  →  the customer's hands.  The sales staff making the transfer to logistics confirm these details on the physical product before dispatch. If what is on the carton does not match what is on the screen, the dispatch stops there.", {
    x: M + 0.3, y: 4.62, w: W - 2 * M - 0.6, h: 0.85, fontSize: 13,
    color: THEME.colors.dk1, isTextBox: true, margin: 0, lineSpacingMultiple: 1.1,
  });
  s.addNotes("Today the system holds zero batches. Every product made from "
    + "now on must be entered with these three fields. This is the single "
    + "biggest change this training asks for.");
}

{
  const s = content("Finished products", "First expiry, first out");
  s.addText("Not first in, first out. The oldest stock is not always the one that expires first.", {
    x: M, y: 1.22, w: 8.5, h: 0.4, fontSize: 14, color: THEME.colors.accent5,
    isTextBox: true, margin: 0,
  });
  bullets(s, [
    "Pick the batch that expires soonest, whatever date it arrived.",
    "Put new stock behind the old, never in front. If it is easier to reach, it will be taken first.",
    "A batch with no expiry recorded sorts LAST in the app — deliberately. An unknown date is not a distant one, and it should be investigated, not shipped.",
    "Check the expiry at picking and again at dispatch. Two chances to catch it.",
    "Anything within its last three months is reported to the supervisor, not quietly shipped.",
  ], { x: M, y: 1.75, w: 7.1, h: 3.6, fontSize: 14 });

  card(s, { x: 8.0, y: 1.75, w: W - M - 8.0, h: 3.5, fill: THEME.colors.lt2, name: "fefo-card" });
  s.addText("Worked example", {
    x: 8.3, y: 1.98, w: 4.1, h: 0.35, fontSize: 15, bold: true,
    color: THEME.colors.dk1, isTextBox: true, margin: 0,
  });
  s.addText([
    { text: "Batch A — received March, expires Dec 2027", options: { breakLine: true } },
    { text: "Batch B — received June, expires Aug 2027", options: { breakLine: true } },
    { text: "", options: { breakLine: true } },
    { text: "FIFO would send A. FEFO sends B.", options: { bold: true, breakLine: true } },
    { text: "", options: { breakLine: true } },
    { text: "Send A and batch B sits until it expires, and we write off goods we were paid to make.", options: {} },
  ], {
    x: 8.3, y: 2.38, w: 4.1, h: 2.6, fontSize: 12.5, color: THEME.colors.accent5,
    isTextBox: true, margin: 0, lineSpacingMultiple: 1.12,
  });
}

{
  const s = content("Finished products", "What may leave, and what may not");
  const states = [
    ["RELEASED", "May be sold and dispatched", THEME.colors.accent2, "Passed its checks and is within date."],
    ["QUARANTINE", "Held. May not be dispatched", THEME.colors.accent3, "Awaiting a decision. Physically separated, not just flagged."],
    ["RECALLED", "Never returns to sale", THEME.colors.accent4, "Permanent. It can only be collected and destroyed."],
    ["EXPIRED", "Never dispatched", THEME.colors.accent4, "Past its date. Move it out of the picking area the day it expires."],
    ["DAMAGED", "Never dispatched", THEME.colors.accent4, "Goes to a damage store and is recorded there."],
  ];
  let y = 1.45;
  states.forEach(([name, verdict, tone, note], i) => {
    card(s, { x: M, y, w: W - 2 * M, h: 0.82, fill: i % 2 ? "FFFFFF" : THEME.colors.lt2,
              name: `state-${i}` });
    s.addShape(pres.ShapeType.roundRect, {
      x: M + 0.22, y: y + 0.19, w: 1.75, h: 0.44, rectRadius: 0.08,
      fill: { color: tone }, objectName: `state-${i}-chip`,
    });
    s.addText(name, {
      x: M + 0.22, y: y + 0.19, w: 1.75, h: 0.44, fontSize: 11.5, bold: true,
      color: "FFFFFF", align: "center", valign: "middle", isTextBox: true, margin: 0,
    });
    s.addText(verdict, {
      x: M + 2.15, y: y + 0.12, w: 3.5, h: 0.58, fontSize: 13.5, bold: true,
      color: THEME.colors.dk1, isTextBox: true, margin: 0, valign: "middle",
    });
    s.addText(note, {
      x: M + 5.8, y: y + 0.12, w: W - 2 * M - 6.05, h: 0.58, fontSize: 12.5,
      color: THEME.colors.accent5, isTextBox: true, margin: 0, valign: "middle",
    });
    y += 0.88;
  });
  s.addText("The app refuses to dispatch a quarantined, recalled, withdrawn or expired batch — both in the software and in the database itself. No code path can let affected goods leave. Returning stock IN is still allowed, because a recall has to be collectable.", {
    x: M, y: 5.95, w: W - 2 * M, h: 0.6, fontSize: 12.5, italic: true,
    color: THEME.colors.dk2, isTextBox: true, margin: 0,
  });
}

// ===========================================================================
// SECTION 4 -- equipment and tools
// ===========================================================================
pres.addSection({ title: "Equipment and tools" });
sectionSlide("Equipment and tools", 4, "Equipment and tools",
  "Sixteen machines, and the tools that keep them running");

{
  const s = content("Equipment and tools", "The equipment register");
  s.addText("Every machine is on the register with its type, serial number, location and status. A machine that is not on the register cannot be maintained, insured or replaced.", {
    x: M, y: 1.22, w: W - 2 * M, h: 0.45, fontSize: 14, color: THEME.colors.accent5,
    isTextBox: true, margin: 0,
  });
  const groups = [
    ["Mixing and holding", "Tank A · Tank B · Tank C · Tank-D · Tank-E · Table top mixer · Paste pump",
     "Clean between products. A residue carried from one batch to the next is a cross-contamination."],
    ["Sealing and finishing", "Band sealer O1 · Band sealer 002 · Band sealer 003 · Tube sealer 1, 2, 3 · Heat gun 1, 2",
     "Hot surfaces. Check the seal on the first units of every run — a weak seal fails in the field, not here."],
    ["Sterilising", "Autoclave-1",
     "The most safety-critical machine we own. Only trained, named operators. Every cycle recorded."],
  ];
  let y = 1.85;
  groups.forEach(([name, items, care], i) => {
    card(s, { x: M, y, w: W - 2 * M, h: 1.52, fill: THEME.colors.lt2, name: `grp-${i}` });
    s.addText(name, {
      x: M + 0.28, y: y + 0.16, w: 4.4, h: 0.34, fontSize: 15.5, bold: true,
      color: THEME.colors.dk2, isTextBox: true, margin: 0,
    });
    s.addText(items, {
      x: M + 0.28, y: y + 0.56, w: 6.6, h: 0.8, fontSize: 12,
      color: THEME.colors.accent1, isTextBox: true, margin: 0,
    });
    s.addText(care, {
      x: M + 7.2, y: y + 0.22, w: W - 2 * M - 7.5, h: 1.1, fontSize: 13,
      color: THEME.colors.accent5, isTextBox: true, margin: 0, valign: "middle",
    });
    y += 1.64;
  });
  s.addNotes("Note the naming drift: Band sealer O1 uses a letter O while 002 "
    + "and 003 use digits, and Tank A/B/C differ from Tank-D/Tank-E. Small "
    + "thing, but it is how two records for one machine begin.");
}

{
  const s = content("Equipment and tools", "Care on a rhythm, not when it breaks");
  const cadence = [
    ["Every shift", THEME.colors.accent2, [
      "Wipe down and clear residue before you leave it",
      "Report any unusual noise, smell, heat or leak the same day",
      "Log the hours or cycles run",
    ]],
    ["Every week", THEME.colors.accent1, [
      "Clean properly, including the parts you cannot see from the front",
      "Check guards, cables, hoses and seals",
      "Check calibration on anything that measures or weighs",
    ]],
    ["Every month", THEME.colors.accent3, [
      "Planned maintenance against the schedule",
      "Update the register: status, location, condition",
      "Review breakdowns — the same fault twice is a cause, not bad luck",
    ]],
  ];
  const w = 3.85, gap = 0.3;
  cadence.forEach(([name, tone, items], i) => {
    const x = M + i * (w + gap);
    card(s, { x, y: 1.5, w, h: 3.6, fill: THEME.colors.lt2, name: `cad-${i}` });
    s.addShape(pres.ShapeType.roundRect, {
      x: x + 0.24, y: 1.74, w: 1.85, h: 0.42, rectRadius: 0.08,
      fill: { color: tone }, objectName: `cad-${i}-chip`,
    });
    s.addText(name, {
      x: x + 0.24, y: 1.74, w: 1.85, h: 0.42, fontSize: 12, bold: true,
      color: "FFFFFF", align: "center", valign: "middle", isTextBox: true, margin: 0,
    });
    s.addText(items.map((t, j) => ({
      text: t, options: { bullet: true, breakLine: j !== items.length - 1 },
    })), {
      x: x + 0.24, y: 2.35, w: w - 0.48, h: 2.5, fontSize: 12.5,
      color: THEME.colors.dk1, isTextBox: true, margin: 0, paraSpaceAfter: 7,
    });
  });
  ruleCard(s, { x: M, y: 5.3, w: W - 2 * M, h: 1.0, tone: THEME.colors.accent4,
    head: "A machine taken out of service is marked out of service",
    body: "Tag it, record it in the app, and tell the supervisor. A broken machine that still looks available will be used by somebody who did not know.",
    name: "oos-rule" });
}

{
  const s = content("Equipment and tools", "Tools: a place for each, each in its place");
  bullets(s, [
    "Every tool has one home. A shadow board or a marked drawer, so a missing tool is obvious at a glance.",
    "Return it when you finish, not at the end of the day.",
    "Nothing loose on or near a machine. A spanner left on a tank is how a tank gets damaged and how somebody gets hurt.",
    "Damaged tools go out of service the moment they are found. A worn blade or a split handle causes injuries.",
    "Cleaning equipment is dedicated. The brush for the chemical area never touches the dressing area.",
    "Count tools into the production area and count them out again before a batch is closed.",
  ], { x: M, y: 1.45, w: 7.2, h: 4.3, fontSize: 14 });

  card(s, { x: 8.1, y: 1.45, w: W - M - 8.1, h: 3.1, fill: "F7EDE2", name: "tool-risk" });
  s.addShape(pres.ShapeType.ellipse, {
    x: 8.4, y: 1.7, w: 0.4, h: 0.4, fill: { color: THEME.colors.accent4 },
    objectName: "tool-risk-dot",
  });
  s.addText("The one that matters most", {
    x: 8.95, y: 1.68, w: 3.5, h: 0.42, fontSize: 14.5, bold: true,
    color: THEME.colors.dk1, isTextBox: true, margin: 0, valign: "middle",
  });
  s.addText("A tool that cannot be found at the end of a batch may be inside the batch. Stop, find it, and do not release the product until you have.\n\nThis is not a theoretical risk. It is the reason tool counts exist in every regulated factory in the world.", {
    x: 8.4, y: 2.25, w: 3.9, h: 2.1, fontSize: 12.5, color: THEME.colors.accent5,
    isTextBox: true, margin: 0, lineSpacingMultiple: 1.1,
  });
}

// ===========================================================================
// SECTION 5 -- safety
// ===========================================================================
pres.addSection({ title: "Safety" });
sectionSlide("Safety", 5, "Safety",
  "Rules that are not open to judgement on the day");

{
  const s = content("Safety", "Non-negotiable");
  const rules = [
    ["PPE every time", "Gloves, coat, and eye protection where chemicals are handled. Not for inspections only.", THEME.colors.accent4],
    ["No eating, drinking or smoking", "Anywhere materials or product are stored or handled. No exceptions for a quick sachet of water.", THEME.colors.accent4],
    ["Hands washed before and after", "Especially before handling anything that will touch a wound.", THEME.colors.accent1],
    ["Aisles and exits clear", "Nothing stored in front of a door, an extinguisher or a panel. Ever.", THEME.colors.accent3],
    ["Spills dealt with now", "Not after the shift. A spill is a slip, a fire risk and a contamination at once.", THEME.colors.accent3],
    ["Lift properly or get help", "Bend the knees, keep it close, and ask. A back injury takes months.", THEME.colors.accent1],
    ["Report it even if nothing happened", "A near miss is free information. The next one may not be.", THEME.colors.accent2],
    ["Stop if unsure", "Nobody has ever been disciplined here for stopping to ask. Stop and ask the supervisor.", THEME.colors.accent2],
  ];
  const w = 6.0, h = 1.12;
  rules.forEach(([head, body, tone], i) => {
    const x = M + (i % 2) * (w + 0.42);
    const y = 1.4 + Math.floor(i / 2) * (h + 0.22);
    card(s, { x, y, w, h, fill: THEME.colors.lt2, name: `safe-${i}` });
    s.addShape(pres.ShapeType.ellipse, {
      x: x + 0.22, y: y + 0.2, w: 0.32, h: 0.32, fill: { color: tone },
      objectName: `safe-${i}-dot`,
    });
    s.addText(head, {
      x: x + 0.66, y: y + 0.14, w: w - 0.9, h: 0.38, fontSize: 13.5, bold: true,
      color: THEME.colors.dk1, isTextBox: true, margin: 0, valign: "middle",
    });
    s.addText(body, {
      x: x + 0.66, y: y + 0.5, w: w - 0.9, h: 0.52, fontSize: 11.5,
      color: THEME.colors.accent5, isTextBox: true, margin: 0,
    });
  });
}

{
  const s = content("Safety", "Chemicals: the ones that will hurt you");
  card(s, { x: M, y: 1.45, w: 6.0, h: 2.7, fill: "F7EDE2", name: "acid-card" });
  s.addShape(pres.ShapeType.ellipse, {
    x: M + 0.28, y: 1.66, w: 0.44, h: 0.44, fill: { color: THEME.colors.accent4 },
    objectName: "acid-dot",
  });
  s.addText("Glacial acetic acid", {
    x: M + 0.86, y: 1.64, w: 4.9, h: 0.46, fontSize: 17, bold: true,
    color: THEME.colors.dk1, isTextBox: true, margin: 0, valign: "middle",
  });
  s.addText("Corrosive. Burns skin and eyes, and the vapour burns airways. Gloves, goggles and ventilation every time — including for a small decant. Never store it beside gauze, cotton or packaging. Know where the eyewash is before you open the container.", {
    x: M + 0.28, y: 2.3, w: 5.45, h: 1.7, fontSize: 13.5,
    color: THEME.colors.accent5, isTextBox: true, margin: 0, lineSpacingMultiple: 1.1,
  });

  card(s, { x: 7.0, y: 1.45, w: W - M - 7.0, h: 2.7, fill: "F7EDE2", name: "active-card" });
  s.addShape(pres.ShapeType.ellipse, {
    x: 7.28, y: 1.66, w: 0.44, h: 0.44, fill: { color: THEME.colors.accent3 },
    objectName: "active-dot",
  });
  s.addText("Actives and Povidone-Iodine", {
    x: 7.86, y: 1.64, w: 4.5, h: 0.46, fontSize: 17, bold: true,
    color: THEME.colors.dk1, isTextBox: true, margin: 0, valign: "middle",
  });
  s.addText("Stains badly and sensitises skin over time. Controlled storage, original containers, and never decanted into an unlabelled vessel. An unlabelled container of anything is treated as hazardous waste — we do not guess.", {
    x: 7.28, y: 2.3, w: 5.4, h: 1.7, fontSize: 13.5,
    color: THEME.colors.accent5, isTextBox: true, margin: 0, lineSpacingMultiple: 1.1,
  });

  card(s, { x: M, y: 4.4, w: W - 2 * M, h: 2.0, fill: THEME.colors.lt2, name: "fill-in" });
  s.addText("To be completed by Bonnesante before this is delivered", {
    x: M + 0.3, y: 4.62, w: 11, h: 0.38, fontSize: 15.5, bold: true,
    color: THEME.colors.dk2, isTextBox: true, margin: 0,
  });
  s.addText([
    { text: "Where the safety data sheets are kept, and who holds the key to the chemical store", options: { bullet: true, breakLine: true } },
    { text: "Location of eyewash, first aid box, extinguishers and the spill kit", options: { bullet: true, breakLine: true } },
    { text: "Named first aider, and the number to call in an emergency", options: { bullet: true } },
  ], {
    x: M + 0.3, y: 5.05, w: W - 2 * M - 0.6, h: 1.25, fontSize: 13.5,
    color: THEME.colors.dk1, isTextBox: true, margin: 0, paraSpaceAfter: 5,
  });
  s.addNotes("These three are deliberately blank. They are facts about this "
    + "building that only Bonnesante can fill in, and inventing them in a "
    + "safety slide would be worse than leaving the gap visible.");
}

// ===========================================================================
// SECTION 6 -- the supervisor's routine
// ===========================================================================
pres.addSection({ title: "Supervisor routine" });
sectionSlide("Supervisor routine", 6, "The supervisor's routine",
  "Keeping the shelf and the app telling the same story");

{
  const s = content("Supervisor routine", "The principle");
  card(s, { x: M, y: 1.4, w: 5.85, h: 2.2, fill: THEME.colors.lt2, name: "truth-card" });
  s.addText("The shelf is the truth", {
    x: M + 0.3, y: 1.62, w: 5.25, h: 0.42, fontSize: 19, bold: true,
    color: THEME.colors.dk2, isTextBox: true, margin: 0,
  });
  s.addText("What is physically there is what we have. No entry in any system changes that.", {
    x: M + 0.3, y: 2.1, w: 5.25, h: 1.3, fontSize: 13.5,
    color: THEME.colors.accent5, isTextBox: true, margin: 0, lineSpacingMultiple: 1.1,
  });

  card(s, { x: 7.05, y: 1.4, w: 5.65, h: 2.2, fill: THEME.colors.lt2, name: "record-card" });
  s.addText("The app is the record", {
    x: 7.35, y: 1.62, w: 5.05, h: 0.42, fontSize: 19, bold: true,
    color: THEME.colors.dk2, isTextBox: true, margin: 0,
  });
  s.addText("It is how everyone else — sales, finance, the MD — sees what we have. When it disagrees with the shelf, they are deciding on fiction.", {
    x: 7.35, y: 2.1, w: 5.05, h: 1.3, fontSize: 13.5,
    color: THEME.colors.accent5, isTextBox: true, margin: 0, lineSpacingMultiple: 1.1,
  });

  s.addText("Reconciliation is the job of making the second match the first — and finding out why it stopped matching.", {
    x: M, y: 3.9, w: W - 2 * M, h: 0.5, fontSize: 17, bold: true, italic: true,
    color: THEME.colors.dk2, isTextBox: true, margin: 0, align: "center",
  });

  ruleCard(s, { x: M, y: 4.6, w: W - 2 * M, h: 1.45, tone: THEME.colors.accent4,
    head: "Never adjust the app to match the count and stop there",
    body: "An adjustment with no cause written against it hides the problem and guarantees it repeats. The count tells you there is a difference; the investigation tells you why. Only the second one prevents the next one.",
    name: "no-silent-adjust" });
}

{
  const s = content("Supervisor routine", "Daily — about fifteen minutes");
  s.addText("Before the floor gets busy. Same time every day.", {
    x: M, y: 1.22, w: W - 2 * M, h: 0.35, fontSize: 14, color: THEME.colors.accent5,
    isTextBox: true, margin: 0,
  });
  const steps = [
    ["Clear yesterday's movements", "Every production output, transfer and dispatch from yesterday is entered. Nothing is left \"to do later\" — later is when it is forgotten."],
    ["Check the negatives", "Any line at or below zero is a movement that happened without a record. Today there are 23. Work them down."],
    ["Walk the three fast movers", "Count three high-turnover items physically. Different three each day. Five minutes, and it catches drift early."],
    ["Look at what is expiring", "Anything inside three months of expiry gets flagged and reported, not left to be discovered at dispatch."],
    ["Confirm receipts", "Transfers sitting unreceived mean stock in transit that nobody owns. Close them."],
  ];
  let y = 1.68;
  steps.forEach(([head, body], i) => {
    stepRow(s, { x: M, y, w: W - 2 * M - 0.2, n: i + 1, head, body,
                 tone: i === 1 ? THEME.colors.accent4 : THEME.colors.accent1 });
    y += 0.95;
  });
}

{
  const s = content("Supervisor routine", "Weekly and monthly counts");
  card(s, { x: M, y: 1.4, w: 6.0, h: 4.3, fill: THEME.colors.lt2, name: "weekly" });
  s.addShape(pres.ShapeType.roundRect, {
    x: M + 0.28, y: 1.64, w: 2.1, h: 0.44, rectRadius: 0.08,
    fill: { color: THEME.colors.accent1 }, objectName: "weekly-chip" });
  s.addText("Weekly cycle count", {
    x: M + 0.28, y: 1.64, w: 2.1, h: 0.44, fontSize: 11.5, bold: true,
    color: "FFFFFF", align: "center", valign: "middle", isTextBox: true, margin: 0 });
  s.addText([
    { text: "Count a slice, not the whole store. Rotate so everything is counted at least quarterly.", options: { bullet: true, breakLine: true } },
    { text: "Count the high-value and fast-moving items more often — monthly, not quarterly.", options: { bullet: true, breakLine: true } },
    { text: "Count blind: do not look at the app figure first. Knowing the expected number changes what you see.", options: { bullet: true, breakLine: true } },
    { text: "Two people on anything of high value. One counts, one records.", options: { bullet: true, breakLine: true } },
    { text: "Record the count, then compare. Write the variance down before adjusting anything.", options: { bullet: true } },
  ], {
    x: M + 0.28, y: 2.25, w: 5.45, h: 3.3, fontSize: 12.5, color: THEME.colors.dk1,
    isTextBox: true, margin: 0, paraSpaceAfter: 8,
  });

  card(s, { x: 7.05, y: 1.4, w: W - M - 7.05, h: 4.3, fill: THEME.colors.lt2, name: "monthly" });
  s.addShape(pres.ShapeType.roundRect, {
    x: 7.33, y: 1.64, w: 2.2, h: 0.44, rectRadius: 0.08,
    fill: { color: THEME.colors.accent3 }, objectName: "monthly-chip" });
  s.addText("Monthly full count", {
    x: 7.33, y: 1.64, w: 2.2, h: 0.44, fontSize: 11.5, bold: true,
    color: "FFFFFF", align: "center", valign: "middle", isTextBox: true, margin: 0 });
  s.addText([
    { text: "Freeze movements for the count window. A count taken while stock moves is not a count.", options: { bullet: true, breakLine: true } },
    { text: "Every store, including the damage stores and both distributor holdings.", options: { bullet: true, breakLine: true } },
    { text: "Count equipment and tools too — against the register, by serial number.", options: { bullet: true, breakLine: true } },
    { text: "Reconcile, investigate, then adjust with a reason on every line.", options: { bullet: true, breakLine: true } },
    { text: "Sign it off and keep it. Last month's sheet is how you prove this month's figure.", options: { bullet: true } },
  ], {
    x: 7.33, y: 2.25, w: 5.1, h: 3.3, fontSize: 12.5, color: THEME.colors.dk1,
    isTextBox: true, margin: 0, paraSpaceAfter: 8,
  });
  s.addNotes("Blind counting is the one people resist and the one that matters "
    + "most. If you know the app says 40, you will count 40.");
}

{
  const s = content("Supervisor routine", "When the count does not match");
  s.addText("Work down the ladder. Most differences are found in the first two rungs.", {
    x: M, y: 1.22, w: W - 2 * M, h: 0.35, fontSize: 14, color: THEME.colors.accent5,
    isTextBox: true, margin: 0,
  });
  const ladder = [
    ["Count it again", "Half of all variances are counting errors. Recount before you do anything else."],
    ["Check the other places it could be", "In transit, on the production floor, in the damage store, in a second record for the same item."],
    ["Check the paperwork", "An unreceived transfer, a dispatch not entered, a production output never recorded."],
    ["Check the dates", "Was it counted before or after a movement on the same day? Timing explains many differences."],
    ["Then, and only then, adjust", "With the reason written. Who counted, what was found, what you believe happened."],
  ];
  let y = 1.65;
  ladder.forEach(([head, body], i) => {
    stepRow(s, { x: M, y, w: 7.4, n: i + 1, head, body,
                 tone: i === 4 ? THEME.colors.accent3 : THEME.colors.accent1 });
    y += 0.92;
  });

  card(s, { x: 8.3, y: 1.65, w: W - M - 8.3, h: 4.3, fill: "F7EDE2", name: "escalate" });
  s.addText("Escalate, do not absorb", {
    x: 8.6, y: 1.88, w: 3.8, h: 0.38, fontSize: 15, bold: true,
    color: THEME.colors.dk1, isTextBox: true, margin: 0,
  });
  s.addText([
    { text: "Tell management the same day when:", options: { breakLine: true } },
    { text: "", options: { breakLine: true } },
    { text: "the same item is short twice running", options: { bullet: true, breakLine: true } },
    { text: "a high-value item is short at all", options: { bullet: true, breakLine: true } },
    { text: "the variance has no explanation you believe", options: { bullet: true, breakLine: true } },
    { text: "a whole batch cannot be accounted for", options: { bullet: true, breakLine: true } },
    { text: "stock is found that should not exist", options: { bullet: true } },
  ], {
    x: 8.6, y: 2.32, w: 3.8, h: 3.4, fontSize: 12, color: THEME.colors.accent5,
    isTextBox: true, margin: 0, paraSpaceAfter: 5,
  });
}

// ===========================================================================
// Close
// ===========================================================================
pres.addSection({ title: "Close" });
{
  const s = content("Close", "What good looks like here");
  const marks = [
    ["Every batch has three facts", "Number, made on, expires on — entered at production, not reconstructed later.", THEME.colors.accent2],
    ["Zero negative lines", "From 23 today. A negative balance is always a missing record.", THEME.colors.accent2],
    ["One record per material", "Povidone-Iodine merged. Nothing new created without searching first.", THEME.colors.accent2],
    ["Nothing expired in the picking area", "Checked at picking and again at dispatch.", THEME.colors.accent2],
    ["Every movement names a person", "So a difference can still be explained three months later.", THEME.colors.accent2],
    ["Counts signed and kept", "Last month's sheet is the evidence for this month's figure.", THEME.colors.accent2],
  ];
  const w = 6.0, h = 1.12;
  marks.forEach(([head, body, tone], i) => {
    const x = M + (i % 2) * (w + 0.42);
    const y = 1.4 + Math.floor(i / 2) * (h + 0.26);
    card(s, { x, y, w, h, fill: THEME.colors.lt2, name: `good-${i}` });
    s.addShape(pres.ShapeType.ellipse, {
      x: x + 0.22, y: y + 0.2, w: 0.32, h: 0.32, fill: { color: tone },
      objectName: `good-${i}-dot` });
    s.addText(head, {
      x: x + 0.66, y: y + 0.13, w: w - 0.9, h: 0.38, fontSize: 13.5, bold: true,
      color: THEME.colors.dk1, isTextBox: true, margin: 0, valign: "middle" });
    s.addText(body, {
      x: x + 0.66, y: y + 0.5, w: w - 0.9, h: 0.52, fontSize: 11.5,
      color: THEME.colors.accent5, isTextBox: true, margin: 0 });
  });
  s.addText("None of this is extra work. It is the same work, done where it can be found again.", {
    x: M, y: 5.6, w: W - 2 * M, h: 0.45, fontSize: 15, italic: true, bold: true,
    color: THEME.colors.dk2, isTextBox: true, margin: 0, align: "center",
  });
}

{
  const s = pres.addSlide({ masterName: "TITLE_DARK", sectionTitle: "Close" });
  s.addText("Keep this on the store wall", {
    x: M, y: 0.7, w: W - 2 * M, h: 0.7, fontSize: 32, bold: true,
    color: "FFFFFF", isTextBox: true, margin: 0, objectName: "qr-title",
  });
  const quick = [
    ["Receiving", "Identity · Quantity · Condition · Dates · Documents"],
    ["Put away", "One material, one place. Label the location. Nothing on the floor."],
    ["Picking", "First expiry, first out. Check the date twice."],
    ["Never dispatch", "Quarantined · Recalled · Expired · Damaged"],
    ["Every movement", "Recorded the same day, with a name on it."],
    ["Every day", "Clear yesterday · Chase negatives · Count three items"],
    ["Found a difference", "Recount · Look elsewhere · Check paperwork · Then adjust, with a reason"],
    ["Unsure about anything", "Stop and ask. Nobody is ever in trouble for asking."],
  ];
  let y = 1.6;
  quick.forEach(([head, body], i) => {
    s.addShape(pres.ShapeType.roundRect, {
      x: M, y, w: W - 2 * M, h: 0.58, rectRadius: 0.08,
      fill: { color: i % 2 ? "15535C" : "123F47" },
      line: { color: "15535C", width: 0 },
      objectName: `qr-${i}`,
    });
    s.addText(head, {
      x: M + 0.25, y, w: 3.0, h: 0.58, fontSize: 13, bold: true,
      color: THEME.colors.accent6, isTextBox: true, margin: 0, valign: "middle",
    });
    s.addText(body, {
      x: M + 3.3, y, w: W - 2 * M - 3.55, h: 0.58, fontSize: 13,
      color: "FFFFFF", isTextBox: true, margin: 0, valign: "middle",
    });
    y += 0.64;
  });
  s.addNotes("Print this slide and put it where the work happens. A rule on a "
    + "wall is followed; a rule in a deck in a drawer is not.");
}

// --- write, then apply the theme -----------------------------------------
const OUT = process.argv[2] || "Bonnesante-Stores-Training.pptx";
(async () => {
  await pres.writeFile({ fileName: OUT });
  const { applyTheme } = require(process.argv[3]);
  await applyTheme(OUT, THEME);
  console.log("written:", OUT);
})();

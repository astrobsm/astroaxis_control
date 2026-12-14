"""The ASTROBSM clinical content, from the product information and seminar.

SOURCE
======
Taken from two Bonnesante documents: "ASTROBSM Product Information" and the
"Wound Care: Principles, Procedure and Products" seminar. Nothing here is
invented. Where the source says something, it says it; where the source is
silent, this file is silent too.

WHAT WAS CHANGED, AND WHY
=========================
Two things in the source are reorganised rather than reproduced.

First, contraindications are pulled out of the prose. In the product
information the sentence that matters most about WoundCare Gauze -- that it
must not go on a dry wound without Hera Gel first -- sits mid-paragraph
between two benefit claims, in a run-on line. Anything that important has to
be impossible to skim past.

Second, FAQs are separated from the dossier. Nobody in a clinic reads a
document; they are asked something and have seconds. The questions are the
useful unit.

CLAIMS ARE CLAIMS
=================
Statements a representative makes about a medical device are regulated, and
several entries here are claims about efficacy. They are reproduced as the
company has written them, marked with their source, and they enter the system
as DRAFT: somebody with authority confirms they match what is registered
before anybody presents them.
"""
from __future__ import annotations

PRODUCT_INFO = "ASTROBSM Product Information"
SEMINAR = "Wound Care: Principles, Procedure and Products (seminar)"


DOSSIERS: list[dict] = [

    # ------------------------------------------------------------------ 1
    {
        "code": "WCX-ANT",
        "product_name": "Wound Clex",
        "strapline": "Wound cleaning and irrigation solution, 500 mL",
        "matches": ["WOUND CLEX"],
        "source_document": PRODUCT_INFO,
        "overview":
            "A wound cleaning and irrigation solution combining 1% povidone "
            "iodine, 0.5% acetic acid and 0.025% hydrogen peroxide, for "
            "antimicrobial cover, debris removal and wound bed preparation.",
        "composition": [
            {"name": "Povidone iodine", "strength": "1%",
             "role": "Broad-spectrum antimicrobial against bacteria, fungi "
                     "and viruses; sustained activity keeps the wound "
                     "environment clean."},
            {"name": "Acetic acid", "strength": "0.5%",
             "role": "Targets Gram-negative bacteria, particularly "
                     "Pseudomonas aeruginosa. Also reduces wound odour and "
                     "aids biofilm disruption."},
            {"name": "Hydrogen peroxide", "strength": "0.025%",
             "role": "Gentle oxidative debridement; lifts necrotic tissue "
                     "and disrupts biofilm. This concentration is low enough "
                     "to avoid the cytotoxicity that would delay healing."},
        ],
        "mechanism": [
            "Povidone iodine eliminates pathogens and maintains a clean "
            "wound environment.",
            "Acetic acid targets Gram-negative organisms, disrupts biofilm "
            "and controls odour.",
            "Hydrogen peroxide releases oxygen, removing necrotic tissue and "
            "disrupting anaerobic growth.",
            "Together the three address infection, biofilm, odour and debris "
            "in one solution rather than needing several products.",
        ],
        "indications": [
            "Acute wounds: surgical incisions, burns, traumatic injuries.",
            "Chronic wounds: diabetic ulcers, venous ulcers, pressure sores.",
            "Infected or heavily contaminated wounds.",
            "Wound bed preparation before dressings or grafts.",
            "Soaking adherent dressings so they can be removed painlessly.",
        ],
        "how_to_use": [
            "Bring the solution to room temperature before use. Cold fluid "
            "cools the wound and hurts.",
            "Irrigate the wound thoroughly, removing debris and necrotic "
            "tissue. Work from the cleanest area outwards and let fluid run "
            "away from the wound.",
            "For edges and cavities, use gauze or swabs soaked in Wound Clex, "
            "held with forceps.",
            "Apply the next dressing to maintain sterility and moisture "
            "balance.",
            "Use at each dressing change, typically once or twice daily "
            "depending on wound condition and exudate.",
        ],
        "contraindications": [
            "Known allergy to iodine, acetic acid or hydrogen peroxide.",
            "Dry wounds.",
            "Exposed internal tissues or organs, and body cavities, without "
            "medical supervision.",
            "Avoid contact with eyes and mucous membranes.",
        ],
        "precautions": [
            "Mild transient stinging may occur on application and usually "
            "settles quickly.",
            "Discontinue if irritation or an allergic reaction occurs.",
            "Use under the guidance of a healthcare professional.",
            "Wear apron, gloves and eye protection when irrigating: "
            "splashing is likely.",
        ],
        "storage": [
            "Store at room temperature, 15-30 degrees C, in a cool dry place.",
            "Keep the container tightly closed after use.",
            "Keep out of direct sunlight and out of reach of children.",
            "Check the expiration date before application.",
        ],
        "evidence": [
            "Zhou X et al. Acetic acid treatment enhances wound healing in "
            "chronic wounds. Ann Plast Surg 2021;86(4):421-429.",
            "Murata M et al. Povidone iodine in wound healing: a review. "
            "J Wound Care 2019;28(12):803-810.",
        ],
        "faqs": [
            ("What is Wound Clex and what does it do?",
             "An advanced wound cleaning solution containing 1% povidone "
             "iodine, 0.5% acetic acid and 0.025% hydrogen peroxide. It "
             "offers broad-spectrum antimicrobial protection, reduces biofilm "
             "formation and prepares the wound bed for healing."),
            ("How is it different from other cleaning solutions?",
             "It combines three agents rather than one: povidone iodine for "
             "broad-spectrum cover, acetic acid against Gram-negative "
             "organisms such as Pseudomonas, and hydrogen peroxide as a "
             "gentle debriding agent. This addresses infection control and "
             "wound bed preparation more completely than a single agent."),
            ("Can it be used on infected wounds?",
             "Yes. It is specifically formulated for infected wounds, "
             "reducing bacterial load and preventing biofilm formation."),
            ("How often should it be applied?",
             "At each dressing change, typically once or twice daily, or as "
             "directed by a healthcare professional."),
            ("Does it delay healing because of the antimicrobial agents?",
             "No. The concentrations are chosen to provide antimicrobial "
             "benefit without harming viable tissue."),
            ("Why is the hydrogen peroxide concentration so low?",
             "0.025% is enough to disrupt biofilm and aid debridement "
             "without the cytotoxicity that would delay healing."),
            ("How does it address biofilm in chronic wounds?",
             "Hydrogen peroxide and acetic acid disrupt biofilm structures, "
             "making bacteria more susceptible to the povidone iodine."),
            ("Does it cause pain on application?",
             "It is formulated to minimise discomfort. Some patients feel "
             "mild stinging which usually subsides quickly."),
            ("Can it be used on children and elderly patients?",
             "Yes, in both paediatric and elderly populations, under the "
             "guidance of a healthcare provider."),
            ("Can it be used with other wound care products?",
             "Yes. It is compatible with most wound dressings and topical "
             "treatments and fits into a comprehensive regimen."),
        ],
    },

    # ------------------------------------------------------------------ 2
    {
        "code": "HERA-GEL",
        "product_name": "Hera Wound Gel",
        "strapline": "Antimicrobial, anti-inflammatory wound dressing gel",
        "matches": ["HERA WOUND GEL", "HERA-WOUND GEL"],
        "source_document": PRODUCT_INFO,
        "overview":
            "A wound dressing gel combining 10% povidone iodine with "
            "bioactive natural ingredients, intended to provide antimicrobial "
            "cover alongside anti-inflammatory and regenerative effects that "
            "a plain povidone iodine ointment does not offer.",
        "composition": [
            {"name": "Povidone iodine", "strength": "10%",
             "role": "Broad-spectrum antimicrobial; reduces infection rates "
                     "with prolonged activity."},
            {"name": "Beta-sitosterol", "strength": "",
             "role": "Anti-inflammatory and antioxidant; reduces "
                     "inflammation, promotes epithelialisation and moisturises "
                     "the wound bed."},
            {"name": "Phellodendron amurense (Amur cork tree bark)",
             "strength": "",
             "role": "Antimicrobial, anti-inflammatory and soothing; reduces "
                     "infection risk and relieves itching."},
            {"name": "Scutellaria baicalensis (Baikal skullcap)",
             "strength": "",
             "role": "Antioxidant and antimicrobial; protects against "
                     "oxidative stress and supports collagen synthesis."},
            {"name": "Coptis chinensis (Chinese goldthread)", "strength": "",
             "role": "Antibacterial and antifungal; combats resistant "
                     "bacteria and reduces wound exudate."},
            {"name": "Pheretima aspergillum (earthworm extract)",
             "strength": "",
             "role": "Natural debriding agent; stimulates fibroblast "
                     "activity and reduces wound odour."},
            {"name": "Beeswax", "strength": "",
             "role": "Protective barrier; retains wound moisture and soothes "
                     "irritation."},
            {"name": "Sesame oil", "strength": "",
             "role": "Emollient and antioxidant; hydrates the wound bed and "
                     "enhances penetration of the other ingredients."},
        ],
        "mechanism": [
            "Povidone iodine provides the antimicrobial base.",
            "Beta-sitosterol and the herbal extracts reduce inflammation and "
            "oxidative stress, supporting granulation and epithelialisation.",
            "Earthworm extract supports enzymatic debridement and reduces "
            "odour.",
            "Beeswax and sesame oil hold moisture at the wound bed, "
            "preventing scab formation.",
        ],
        "indications": [
            "Chronic wounds: diabetic ulcers, pressure sores.",
            "Acute wounds: burns, surgical incisions, traumatic wounds.",
            "Infected wounds and difficult-to-heal wounds.",
            "Post-surgical wound care.",
            "Burns and split-thickness skin graft donor sites.",
            "Dry wound beds, including before applying WoundCare Honey Gauze.",
        ],
        "how_to_use": [
            "Clean the wound with a suitable wound cleaning solution such as "
            "Wound Clex.",
            "Apply a thin, even layer over the wound bed using a sterile "
            "applicator.",
            "Cover with an appropriate dressing: gauze or a non-adherent "
            "dressing.",
            "Change the dressing and reapply as the wound care provider "
            "directs, typically once or twice daily.",
        ],
        "contraindications": [
            "Known allergy to any ingredient, including iodine.",
        ],
        "precautions": [
            "Seek advice before use in pregnancy, lactation or in children.",
            "Generally well tolerated; mild irritation or sensitivity occurs "
            "rarely.",
            "Discontinue and seek advice if a severe reaction occurs.",
        ],
        "storage": [
            "Store in a cool, dry place away from direct sunlight.",
            "Close the lid tightly after each use to maintain integrity.",
        ],
        "evidence": [
            "Lee H et al. Beta-sitosterol promotes dermal fibroblast activity "
            "and enhances wound closure in vitro. J Dermatol Sci "
            "2020;98(1):51-59.",
            "Gao Z et al. Antioxidant and anti-inflammatory activities of "
            "Scutellaria baicalensis. J Ethnopharmacol 2021;273:114003.",
            "Li Y et al. Antibacterial activity of Coptis chinensis against "
            "Staphylococcus aureus including MRSA. J Ethnopharmacol "
            "2018;214:1-6.",
            "Wang Z et al. Earthworm extract enhances fibroblast migration "
            "and proliferation. Biol Pharm Bull 2020;43(5):742-748.",
            "Park JH et al. Phellodendron amurense bark extract inhibits "
            "inflammation. Biomed Res Int 2018;2018:1-8.",
            "Khalil MI, Sulaiman SA. Beeswax: a natural barrier agent. "
            "Am J Pharm Toxicol 2021;16(4):192-198.",
        ],
        "faqs": [
            ("What is Hera Wound Gel?",
             "An advanced wound care product combining 10% povidone iodine "
             "with bioactive ingredients including beta-sitosterol, "
             "Phellodendron amurense, Scutellaria baicalensis, Coptis "
             "chinensis, Pheretima aspergillum, beeswax and sesame oil."),
            ("How does it differ from regular povidone iodine ointment?",
             "Povidone iodine alone provides infection control. This adds "
             "anti-inflammatory, antioxidant and regenerative properties, a "
             "moist healing environment from beeswax and sesame oil, and "
             "support for enzymatic debridement."),
            ("Can it be used on infected wounds?",
             "Yes. The 10% povidone iodine provides robust antimicrobial "
             "activity, and Scutellaria baicalensis and Coptis chinensis add "
             "activity against resistant bacteria and fungi."),
            ("How does it address wound odour?",
             "Pheretima aspergillum promotes enzymatic debridement of "
             "necrotic tissue, creating a cleaner wound bed."),
            ("Can it be used for burns?",
             "Yes. It soothes the wound, reduces infection risk and supports "
             "healing. The product is also indicated for split-thickness "
             "skin graft donor sites."),
            ("Is it safe for all patients?",
             "For most patients when used as directed. Those with known "
             "allergies to any component should avoid it, and advice should "
             "be sought before use in pregnancy, lactation or children."),
            ("Is it compatible with other wound care products?",
             "Yes, with most standard dressings. It is applied under "
             "WoundCare Honey Gauze on drier wound beds."),
            ("Are there side effects?",
             "It is generally well tolerated. Mild irritation or sensitivity "
             "occurs rarely; discontinue and seek advice if a severe "
             "reaction occurs."),
        ],
    },

    # ------------------------------------------------------------------ 3
    {
        "code": "WC-GAUZE",
        "product_name": "WoundCare Honey Gauze",
        "strapline": "Honey-based povidone iodine dressing, 10 cm x 10 cm, "
                     "5 sachets",
        "matches": ["WOUNDCARE HONEY GAUZE"],
        "source_document": PRODUCT_INFO,
        "overview":
            "A wound dressing combining 95% medical-grade honey with 5% "
            "povidone iodine in a dense gauze matrix, giving controlled and "
            "sustained release of both into the wound bed. For moderate to "
            "heavily exuding wounds.",
        "composition": [
            {"name": "Medical-grade honey", "strength": "95%",
             "role": "Antibacterial, antifungal and antiviral. High "
                     "osmolarity draws fluid from the wound, creating a moist "
                     "environment; nutrients and enzymes support tissue "
                     "repair; promotes autolytic debridement."},
            {"name": "Povidone iodine", "strength": "5%",
             "role": "Broad-spectrum antimicrobial, released slowly from the "
                     "matrix; penetrates biofilm."},
            {"name": "Dense gauze matrix", "strength": "",
             "role": "Holds and gradually releases the actives; conforms to "
                     "the wound bed; reduces the frequency of changes."},
        ],
        "mechanism": [
            "Honey's high sugar content draws water out of bacteria by "
            "osmosis, dehydrating and killing them.",
            "Honey creates an acidic pH of 3.2 to 4.5, which inhibits "
            "bacterial growth and promotes fibroblast activity.",
            "Enzymatic activity releases hydrogen peroxide at low "
            "concentrations, adding antimicrobial effect.",
            "Povidone iodine is released slowly from the gauze matrix, "
            "giving long-lasting protection and penetrating biofilm.",
        ],
        "indications": [
            "Chronic wounds: diabetic foot ulcers, venous leg ulcers, "
            "pressure sores.",
            "Acute wounds: burns, surgical incisions, traumatic wounds.",
            "Infected wounds or wounds at high risk of infection.",
            "Necrotic or sloughy wounds requiring debridement.",
            "Shallow to moderately deep cavities. For deep or tunnelling "
            "wounds, pair with other packing suitable for those cases.",
        ],
        "how_to_use": [
            "Clean the wound thoroughly with a suitable cleansing solution "
            "such as Wound Clex.",
            "On a drier wound bed, apply a layer of Hera Wound Gel FIRST.",
            "Apply the gauze directly onto the wound bed, ensuring complete "
            "coverage.",
            "Secure with an appropriate secondary dressing or bandage.",
            "Change every 24 to 48 hours, or as advised, depending on exudate "
            "and the condition of the wound bed.",
        ],
        # The single most important line in the source document, and in the
        # source it sits mid-paragraph between two benefit claims.
        "contraindications": [
            "DO NOT USE ON DRY WOUNDS. The product is designed for moist "
            "wound environments. Apply a layer of Hera Wound Gel first.",
            "Known allergy to honey or to iodine.",
            "Severe iodine sensitivity.",
        ],
        "precautions": [
            "Monitor for signs of allergic reaction or sensitivity.",
            "Seek advice in severe iodine sensitivity or thyroid disease.",
            "Follow healthcare provider recommendations for use.",
        ],
        "storage": [
            "Store in a cool, dry place away from direct sunlight.",
            "Ensure the packaging is sealed properly after each use.",
            "Check the expiration date before use.",
        ],
        "evidence": [
            "Jull AB et al. Honey as a topical treatment for wounds. "
            "Cochrane Database Syst Rev 2015;(3):CD005083. 26 trials, 3,011 "
            "participants: partial-thickness burns healed a mean 4.7 days "
            "faster with honey than conventional dressings (high certainty).",
            "Jull 2015: honey matched silver sulfadiazine for burn healing "
            "with fewer adverse events.",
            "Majtan J. Honey: an immunomodulator in wound healing. J Appl "
            "Biomed 2014;12(2):73-84.",
            "Sonmez MG et al. Topical honey versus povidone iodine dressings: "
            "systematic review and meta-analysis. Int J Low Extrem Wounds "
            "2022;21(3):229-238.",
        ],
        "faqs": [
            ("What is WoundCare Gauze?",
             "A honey-based povidone iodine dressing combining 95% "
             "medical-grade honey with 5% povidone iodine in a dense gauze "
             "matrix, giving sustained antimicrobial protection."),
            ("Can it be used on a dry wound?",
             "Not on its own. It is designed for moist wound environments. "
             "Apply a layer of Hera Wound Gel first, or choose a different "
             "dressing."),
            ("What makes it different from an ordinary honey dressing?",
             "The addition of povidone iodine, and a dense gauze structure "
             "that releases both actives gradually rather than all at once."),
            ("How often should it be changed?",
             "Every 24 to 48 hours, or as the healthcare provider "
             "recommends, depending on exudate and the wound bed."),
            ("Can it be used on infected wounds?",
             "Yes. The honey and povidone iodine combination reduces "
             "bacterial load and supports healing."),
            ("Is it effective for deep or tunnelling wounds?",
             "It suits shallow to moderately deep wounds. For deep or "
             "tunnelling wounds it should be paired with additional products "
             "suitable for those cases."),
            ("Can it be used on paediatric and elderly patients?",
             "Yes, though a healthcare provider should guide use in "
             "sensitive populations."),
            ("How does it reduce the frequency of dressing changes?",
             "The dense matrix releases honey and iodine gradually, "
             "maintaining efficacy over time."),
            ("What are the benefits of the honey?",
             "It promotes moist wound healing, has natural antimicrobial "
             "properties effective against a wide range of bacteria "
             "including resistant strains, draws out exudate and necrotic "
             "tissue to aid autolytic debridement, and soothes the bed."),
            ("Is it safe for all patients?",
             "Not for patients with known allergy to honey or iodine, and "
             "not where the wound is dry."),
        ],
    },
]


# ---------------------------------------------------------------------------
# Teaching material
# ---------------------------------------------------------------------------

RESOURCES: list[dict] = [
    {
        "code": "SEM-WOUNDCARE",
        "title": "Wound Care: Principles, Procedure and Products",
        "kind": "SEMINAR",
        "source_document": SEMINAR,
        "summary":
            "A clinical seminar on treating the whole patient, performing a "
            "safe aseptic dressing, and using the ASTROBSM range. Four parts: "
            "understanding wounds, principles of care, the dressing "
            "procedure, and the products.",
        "sections": [
            {
                "heading": "Treat the patient, not just the wound",
                "points": [
                    "The best dressing cannot heal a wound whose cause has "
                    "not been treated.",
                    "Cause: why did it happen?",
                    "Circulation: perfusion and oedema.",
                    "Nutrition: protein, vitamins, zinc.",
                    "Comorbidities: diabetes, HIV, anaemia, renal disease.",
                    "Pain and psychosocial: mood, finances, support.",
                    "Only then: the wound bed and the dressing.",
                ],
            },
            {
                "heading": "The four phases of healing",
                "points": [
                    "Haemostasis, minutes to hours: vasoconstriction, "
                    "platelet plug, fibrin clot.",
                    "Inflammation, about days 1 to 4: neutrophils and "
                    "macrophages clear bacteria and debris.",
                    "Proliferation, about days 4 to 21: granulation, new "
                    "vessels, collagen, contraction, epithelialisation.",
                    "Remodelling, 3 weeks to 1 to 2 years: collagen "
                    "reorganises; scar reaches about 80% of normal skin "
                    "strength.",
                    "Chronic wounds get stuck in inflammation. The job is to "
                    "remove what keeps them there: infection, biofilm, dead "
                    "tissue, pressure, poor blood flow, poor nutrition.",
                ],
            },
            {
                "heading": "Assessing the wound bed by colour",
                "points": [
                    "Black, necrosis or eschar: debride, unless a dry stable "
                    "heel or an ischaemic limb.",
                    "Yellow, slough: debride; autolysis with honey or gels.",
                    "Red, granulation: protect and keep moist.",
                    "Pink, epithelialisation: protect the new tissue.",
                    "Green, infection: antimicrobial treatment; assess spread.",
                    "Record at every change: site and cause; size in cm with "
                    "undermining and tunnelling; tissue type as a percentage "
                    "of each colour; exudate amount, colour and odour; edges; "
                    "surrounding skin; pain score 0 to 10; photograph with "
                    "consent.",
                ],
            },
            {
                "heading": "Wound bed preparation: TIMERS",
                "points": [
                    "T, Tissue: remove non-viable tissue.",
                    "I, Infection and inflammation: identify and treat "
                    "infection and biofilm.",
                    "M, Moisture balance: add moisture to dry wounds, manage "
                    "excess exudate.",
                    "E, Edge of wound: check edges advance; address rolled or "
                    "undermined edges.",
                    "R, Regeneration and repair: consider advanced therapies "
                    "if still stalled.",
                    "S, Social factors: health literacy, finances, support, "
                    "adherence.",
                ],
            },
            {
                "heading": "Recognising wound infection",
                "points": [
                    "Local: new or increasing pain; redness and warmth within "
                    "2 cm of the edge; swelling and induration; pus, "
                    "increased exudate, malodour; friable bleeding "
                    "granulation; delayed healing.",
                    "Spreading: redness beyond 2 cm; lymphangitis, crepitus; "
                    "breakdown with satellite lesions; deep tissue or bone "
                    "involvement.",
                    "Systemic: fever or hypothermia; tachycardia, "
                    "hypotension; confusion, raised white count. Sepsis is an "
                    "emergency referral.",
                ],
            },
            {
                "heading": "The dressing procedure, twelve steps",
                "points": [
                    "1. Assess and plan.",
                    "2. Explain and obtain consent; agree a stop signal.",
                    "3. Pain control: pre-medicate so peak effect covers the "
                    "procedure.",
                    "4. Safe environment: clean area, fans off, good light, "
                    "privacy.",
                    "5. Hand hygiene and PPE.",
                    "6. Sterile field using aseptic non-touch technique.",
                    "7. Remove the old dressing painlessly: soak adherent "
                    "dressings with warmed Wound Clex or saline; never rip.",
                    "8. Irrigate with Wound Clex.",
                    "9. Swab only if infected, by the Levine technique.",
                    "10. Apply Hera Wound Gel.",
                    "11. Pack with WoundCare Honey Gauze, loosely; leave a "
                    "visible tail and record the number of pieces.",
                    "12. Secure, dispose, document and educate.",
                ],
            },
            {
                "heading": "Aseptic Non-Touch Technique",
                "points": [
                    "Key-Parts: anything that touches the wound -- gauze, "
                    "irrigation tip, packing, instruments.",
                    "Key-Sites: the wound itself and any puncture site.",
                    "Never touch Key-Parts or Key-Sites directly, even with "
                    "gloves; use forceps or touch only non-contact edges.",
                    "Standard-ANTT for simple short wounds with few key "
                    "parts; non-sterile gloves usually acceptable.",
                    "Surgical-ANTT for large, complex or cavity wounds; "
                    "critical aseptic field and sterile gloves.",
                    "If you cannot do the procedure without touching key "
                    "parts, use Surgical-ANTT.",
                ],
            },
            {
                "heading": "Wound swab by the Levine technique",
                "points": [
                    "Swab only when there are clinical signs of infection.",
                    "Cleanse first with sterile saline: antiseptics can kill "
                    "organisms in the sample.",
                    "Choose the cleanest viable tissue, avoiding pus, slough "
                    "and necrotic tissue. At least 1 cm2 must be visible.",
                    "Moisten the swab with sterile saline.",
                    "Press firmly on 1 cm2 and rotate for 5 seconds, enough "
                    "to express tissue fluid.",
                    "One swab per wound, into transport medium; do not touch "
                    "the tip. Send the same day where possible.",
                ],
            },
            {
                "heading": "Matching products to wounds",
                "points": [
                    "Diabetic foot ulcer: Wound Clex, Hera Gel, Honey Gauze. "
                    "Always also offload, control glucose, assess vascular "
                    "supply and bone.",
                    "Venous leg ulcer: Wound Clex, Hera Gel if drier, Honey "
                    "Gauze. Always also compression after ABPI, elevation.",
                    "Pressure injury stage 2 to 4: all three. Always also "
                    "reposition, support surface, nutrition.",
                    "Burns and donor sites: Wound Clex, Hera Gel, Honey Gauze "
                    "if exuding. Always also fluids, nutrition, pain control, "
                    "tetanus.",
                    "Infected or sloughy wound: all three. Swab if infected; "
                    "systemic antibiotics if spreading.",
                    "Surgical or traumatic: Wound Clex, Hera Gel, Honey Gauze "
                    "for cavities. Remove foreign bodies; check tetanus.",
                    "Guide only: choose after clinical assessment and "
                    "according to exudate level and wound bed.",
                ],
            },
            {
                "heading": "What the evidence says",
                "points": [
                    "Cochrane review (Jull et al., 2015), 26 trials and 3,011 "
                    "participants: partial-thickness burns healed a mean 4.7 "
                    "days faster with honey than with conventional dressings, "
                    "high-certainty evidence.",
                    "Honey matched silver sulfadiazine for burn healing with "
                    "fewer adverse events.",
                    "Acetic acid is an established topical agent against "
                    "Pseudomonas in wounds.",
                    "Povidone iodine is a long-established broad-spectrum "
                    "antiseptic for infected or heavily colonised wounds.",
                    "Evidence for many chronic wound types remains low "
                    "certainty: assessment and treatment of the cause remain "
                    "essential. Say this plainly rather than overstating.",
                ],
            },
        ],
        "references": [
            "Lazarus GS et al. Definitions and guidelines for assessment of "
            "wounds. Arch Dermatol 1994;130:489-93.",
            "Edsberg LE et al. Revised NPUAP pressure injury staging system. "
            "J Wound Ostomy Continence Nurs 2016;43(6):585-97.",
            "Atkin L et al. Implementing TIMERS. J Wound Care "
            "2019;28(Suppl 3a):S1-S50.",
            "IWGDF. Guidelines on diabetes-related foot disease, 2023.",
            "Jull AB et al. Honey as a topical treatment for wounds. Cochrane "
            "Database Syst Rev 2015;(3):CD005083.",
            "Association for Safe Aseptic Practice. ANTT Clinical Practice "
            "Framework.",
            "Public Health Wales Microbiology. Wound swab: Levine technique.",
        ],
    },
]

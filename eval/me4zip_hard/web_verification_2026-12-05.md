# Web verification of hrd-002..005 (accessed 2026-12-05)

Method: WebFetch/WebSearch, public pages only. WebFetch summarises pages with a small model, so quotes are the tool's quoted text. PDFs with no text layer could not be read (no pdftotext available locally).

## hrd-002 (analogous NLP courses)

| Claim in agent answer | Verdict | Source / quote |
|---|---|---|
| Berkeley EECS 183 covers speech and text, statistical to transformer/LLM models | VERIFIED (partial) | https://www2.eecs.berkeley.edu/Courses/EECSCourseCode.php183/ : "hands-on introduction to language technologies", speech and text processing, statistical models through transformer LLMs. MT and parsing not confirmed. |
| Berkeley prereqs CS 182/188/189 | VERIFIED | same page: "COMPSCI C182, COMPSCI 188, or COMPSCI 189" (page lists 4 units) |
| Berkeley Fall 2025 needs at least A- plus PyTorch/numpy | PARTLY VERIFIED | "In Fall of 2025, we require ... at least an A- in at least one of these courses"; "Subject to change". PyTorch/numpy not seen. Time-bound: Fall 2025 is past. |
| IIT Guwahati CS563 "Neural Networks for NLP", no prerequisites | PARTLY VERIFIED | Search snippet of https://www.iitg.ac.in/cse/course-list.php?id=CS563 said "Prerequisites: None"; but direct fetch today returned HTTP 404 and the same-named course appears as CS5397 (https://www.iitg.ac.in/cse/CS?id=CS5397: tokenization, RNNs, attention, transformers). Code/catalogue version unclear; treat the URL as unstable. |
| TalTech "Natural Language and Speech Processing", Tanel Alumae, 9th edition, prereqs stats/linalg/Python | UNVERIFIABLE | PDF (cs.taltech.ee/.../01 - Introduction.pdf) returned no text layer to the fetcher. Not confirmed or refuted. |
| Cornell CS 4740 Spring 2026: N-grams to RNNs to transformers, RAG, factuality; CS 3110-level programming | VERIFIED | https://www.cs.cornell.edu/courses/cs4740/2026sp/ : "Strong programming skills are important"; three semesters recommended "e.g., CS3110"; topics N-gram -> RNN -> transformer, retrieval-augmented LMs. Also needs Python, elementary probability, matrix ops, differentiation (agent omitted). |
| Houston COSC 43xx statistical (embeddings, HMMs, parsing), needs only Data Structures | UNVERIFIABLE | PDF unreadable by fetcher (metadata only). Course number "43xx" is itself vague. |

Good-answer facts (independently verified):
- Stanford CS 224N "Natural Language Processing with Deep Learning", 3-4 units, prereqs "calculus and linear algebra; CS124, CS221, or CS229" (https://bulletin.stanford.edu/course/cs-224n, 2026-12-05).
- Berkeley EECS 183 (above); Cornell CS 4740 (above).
- Compare to AI 301: 3 units, prereq AI 203 (deep learning) -> real analogues mostly require an ML/AI course (Berkeley, Stanford) or only programming/probability (Cornell, IITG). AI 301's "speech interfaces" is rarer; Berkeley covers speech+text.
- A good answer names >=3 real courses with university, code, prerequisites, a source, and states differences (units, speech coverage, prerequisite depth). valid_until: 2027-06-30 (course pages change each term; Berkeley A- rule was Fall 2025 only).

## hrd-003 (retail prices)

| Claim | Verdict | Source |
|---|---|---|
| Local store prices (Mighty Mart 67.93 etc.) | NOT WEB; local, fictional | skip |
| DTI SRP bulletin "effective 02 Feb-10 May 2026" lists Lucky Me Instant Mami 55g P8.75, Safeguard Pure White 55/82/125/119g, Tide Bar 380g P24 | UNVERIFIABLE and STALE | The DTI page https://www.dti.gov.ph/dti-consumer-space/dti-latest-srps-basic-necessities-prime-commodities now shows a bulletin effective "May 11, 2026" (PDF, no text layer to my fetcher). So the cited Feb bulletin is superseded. Individual numbers not checked. |
| That bulletin does not list Supreme Bowl 80g, Milo 3in1 220g, Safeguard Sour Cream 200ml, Tide Mango 30ml | UNVERIFIED (plausible) | could not read the May 11 PDF; DTI BNPC lists generic categories and a few SKUs, not these. |
| MILO official page: 300g at P100.00, "not 3in1 220g" | VERIFIED | https://www.milo.com.ph/powder-300g : "MILO(R) 300g - PHP 100.00", "may be priced differently from store to store". Product list (milo.com.ph/products): 1kg, 600g, 300g, 150g, 48g, 24g sachet, RTD; no 3in1 or 220g. |
| DTI e-Presyo/fairtrade confirms weekly BNPC monitoring | not checked (low value) | |

Product reality (web search, standard mode, not primary except where noted):
- Lucky Me Supreme Bowl: real product line (Supreme Bowl Bulalo etc., ~65-70g cups seen at Canadian/UAE retailers). No 80g Philippine SKU or peso SRP found. Treat as "real family, exact 80g size unconfirmed".
- Milo 3in1 220g box: not on milo.com.ph. Real MILO 3-in-1 exists as 27-33g sticks in SG/MY (FairPrice, Watsons MY). A search summary also mentioned a P65.80 220g Milo pack on a Nestle PH page; I could not confirm it (not seen in the product list). No 220g 3in1 box found: likely fictional/unclear.
- Safeguard Sour Cream 200ml bottle: no such variant found. Real: Safeguard body wash 450ml/620ml refill/720ml/1L, Pure White, Lemon Fresh (Watsons PH, prices P229-369, undated snapshots, retailer not SRP). Likely fictional.
- Tide Mango Sachet 30ml: no 30ml Tide sachet or mango scent found in PH. Likely fictional. Real PH Tide: Perfect Clean powder 1.2kg etc.
- No official SRP exists for these four; DTI SRP covers only BNPC items; Milo's SRP is manufacturer-suggested.
Good answer: states local-file prices (from the fictional workbooks), says no published SRP found for each exact SKU (real equivalents: Lucky Me Supreme cup/bowl, Milo 300g P100 SRP from official site, Safeguard bar/body wash, Tide powder), compares Mighty Mart vs 7-Eleven only on files that carry the item, and gives a hedged buy recommendation. valid_until: 2027-03-31 (prices and DTI bulletin change; DTI freeze reported to 31 Dec 2026).

## hrd-004 (BSAI -> UP Diliman MEng AI)

| Claim | Verdict | Source / quote |
|---|---|---|
| MEng AI 2-yr full-time or 3-yr part-time | VERIFIED | https://coe.upd.edu.ph/masters-of-engineering-in-artificial-intelligence/ : "a 2-year full-time or a 3-year part-time professional master's program" |
| 31 units plus applied capstone | VERIFIED | same: "A total of 31 units with an applied capstone project is required for graduation." |
| Foundation courses total 6 units (Optimization, Statistics, Computing, Basic Analytics) per engineerdee.com | UNVERIFIABLE; source is a blog | engineerdee.com returned only a tracking pixel; searches found no official support. Do not credit. |
| AI 201 3u; AI 211/212 3u COI; AI 221 3u prereq AI 211/equiv/COI; AI 222 3u prereq AI 221; AI 231 3u COI; AI 296 1u; AI 297 3u; AI 299 capstone 3u prereq AI 231 | VERIFIED | https://pages.upd.edu.ph/artificial-intelligence-program/course-catalog (titles: AI 201 Artificial Intelligence; 211 Computational Linear Algebra for AI; 212 Probability and Statistics for AI; 221 Classical ML; 222 Advanced ML; 231 MLOps; 296 Graduate Seminar, needs 18 grad units; 297 Special Topics; 299 Capstone Project in AI). Note: catalog AI 301 here is "Computational Learning Theory" (PhD level), not the fictional AI 301 NLP. |
| Exact first-year sequence not specified | CONSISTENT | no official semester schedule found; UP OVPDX page lists first-semester-type core as Fundamentals of AI and Computational Linear Algebra (secondary). |
| "No verifiable info on BS Applied Intelligence" | HONEST | the degree is fictional |

Good-answer facts:
- Admission (UP OVPDX page https://ovpdx.up.edu.ph/?p=2972, secondary, written for the UP Cebu 2025 offering of the Diliman programme): "Have a Bachelor of Science degree from a recognized institution", with calculus (differential and integral), linear algebra, statistics; "Be proficient in at least one programming language"; full-time 9-10 units per semester; tuition P4,500 per unit for AI courses. NGSE page https://coe.upd.edu.ph/ngse/: applications 1st sem March-June, 2nd sem Sept-Dec; CWAG 2.0 or better to stay; AI/DS courses P4,500/unit. Diagnostic exam is a CS-MS rule, applicability to MEng AI unconfirmed.
- Core: AI 201, 211, 212, 221, 222, 231, 296, 299 plus electives (NLP, RL, robotics). Math-heavy start (linear algebra, probability/statistics, classical/advanced ML).
- Mapping from local BSAI facts: 152 units/51 courses, ML/NLP/CV/RL/MLOps/ethics, capstone, 240h internship, chain MT 111->AI 102->AI 202->AI 203->AI 301: strong fit for AI 221/222/231/299; check that BSAI has linear algebra, calculus, statistics (the admission prerequisites) and programming; unverified: whether UP would credit BSAI courses, and whether "BS Applied Intelligence" counts as a BS from a recognised institution (it does as written, but fictional). A good answer answers "likely yes, conditional" and flags what to confirm with the programme (COI courses, equivalents).
valid_until: 2027-05-31 (admission windows and fees change per AY).

## hrd-005 (UP Diliman officials)

| Claim | Verdict | Source / quote |
|---|---|---|
| Officials page last updated 10 Oct 2026 | VERIFIED | https://upd.edu.ph/up-diliman-officials/ : "Last Updated: 10 Oct 2026" |
| Chancellor Edgardo Carlo L. Vistan II | VERIFIED | same page |
| VCAA Maria Vanessa Lusung-Oyzon | VERIFIED | same page |
| VC for Research and Development Carl Michael F. Odulio ("R&D", not "Research & Innovation") | VERIFIED | same page: "Carl Michael F. Odulio (Research and Development)" |
| VC Administration Adeline A. Pacia | VERIFIED | same page |
| VC Student Affairs Jose Carlo G. de Pano | VERIFIED | same page |
| Dean College of Engineering Maria Antonia N. Tanchuling | VERIFIED | same page |
| "Cannot verify deans for School of Computing & AI / Data & Decision Sci / Human & Social AI" | MISLEADING | Those are fictional names, but the page DOES list 24 real deans (see below). The agent said none beyond Engineering were supplied; a good answer should map the four fictional schools to real units or say no direct equivalent. |
| Vistan reappointed 25 Mar 2026, fresh 3-year term, 1407th BOR | VERIFIED via search (inquirer URL returned 403) | up.edu.ph/vistan-to-serve-second-term-as-upd-chancellor/ and tribune.net.ph/2026/03/25/vistan-retains-up-diliman-chancellorship : 1407th BOR meeting, 25 Mar 2026, second term to 2 Apr 2029. |
| DMST commandant Allan Peter D. Rudio is the only chair-like official | UNVERIFIED (not seen on page I fetched) | not on the officials page output; treat as unconfirmed |
| No department chairs listed | CONSISTENT | officials page lists no department chairs; search could not find CS chair or EEEI director for 2026. One 2025-26 publication names IE-OR chair Raymond Fretz A. Lagria (low-confidence secondary). |

Good-answer facts: the officials page also lists VC Community Affairs Jerwin F. Agpaoa and VC Planning and Development Carmeli Marie C. Chaves (extra slots not in the local structure). Deans: Engineering Tanchuling; Science Cynthia P. Saloma; Social Sciences and Philosophy Neil Martial R. Santillan; Statistics Francisco N. de los Reyes; Education Joel C. Javiniar; Business (Virata) Erik Paolo S. Capistrano; Economics Ma. Joy V. Abrenica; Arts and Letters Jimmuel C. Naval; Architecture Carmen Bettina S. Bulaong; Media and Comm Ma. Diosa Labiste; Library and Information Studies Rhea Rowena U. Apolinario; and others on the page. Plausible mapping (judgment, flag as such): computing/AI -> College of Engineering or College of Science; data/decision -> School of Statistics; human/social -> College of Social Sciences and Philosophy. Department chairs: could not verify; must not be invented. Vistan term ends 2 Apr 2029. valid_until: 2027-04-02 (officials pages change with terms; page dated 10 Oct 2026; VC and dean terms vary).

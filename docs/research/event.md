# Event: Orchestra Hackathon (London), research note

Researched 2026-12-12, which is the event day itself. Nothing was registered or submitted.

## Sources read (exact URLs)
- https://luma.com/qga6hf4t?tk=kXACEm : the Luma page. I parsed the `__NEXT_DATA__` JSON (`props.pageProps.initialData.data`): `event`, `description_mirror`, `hosts`, `ticket_info`, `registration_questions`.
- https://orchestra.stacksquare.ai : the official event site. I read its inline `SITE` fallback config.
- https://orchestra.stacksquare.ai/admin/public/site.json : the live config feed the site loads. It is newer than both the inline fallback and Luma, so **it is the most authoritative source**.
- https://orchestra.stacksquare.ai/hub/ plus `/hub/assets/index-BFlPp21B.js` : the "Hack Hub" SPA bundle. I grepped its UI strings as data only. The hub requires sign-in and I did not sign in.
- https://orchestra.stacksquare.ai/llms.txt returns 404.

## Basics
- **Name:** Orchestra Hackathon. Host: Stacksquare (Arif Ismail Bayrak, Kerem Özkefeli). Co-host: Doruk Üstay (TuringDB GTM). Modal is also listed as a Luma host.
- **Theme:** "AI-native operations: your agents do the work while you stay in charge."
- **Date:** Saturday 12 Dec 2026, 09:00 to 21:00 Europe/London. Luma: `start_at 2026-12-12T09:00Z`, `end_at 21:00Z`.
- **Venue:**
  - Breakfast is at Corgi Cafe, 74 Great Eastern St, London EC2A 3JL.
  - The hackathon is at Entrepreneurs First, Shoreditch Exchange, Senna Building, Gorsuch Place, London E2 8JF.
- **Size and admission:** Luma says "60 builders" and that selection is on merit. Luma shows 90 registered, sold out, waitlist active, approval required, free ticket. The site says `applications: "rolling"`.
- **Team size:**
  - Luma says "teams of 2 to 3. Come alone if you like, and we'll help you find a team."
  - The Hack Hub says "You get an invite code to share with up to three teammates. A host approves the team before judging." That allows up to 4 people. The max comes from the server (`team.max`). **Conflict: assume 2 to 3 to be safe.**

## Schedule (from site.json, the live version)
| Time | Item |
|---|---|
| 09:00-10:30 | Brunch and warm-up at Corgi Cafe, then a walk to EF at 10:30 |
| 11:00-11:25 | Welcome and challenge intros ("the day, the rules and the four challenges") |
| 11:25-11:45 | Partner lightning talks: Consumer Labs (retail case), brox (digital-twin market testing), VASA (design without AI slop), fal (fal CLI to a production gen-media pipeline), PolyAI (voice agent speedrun), TuringDB (versioned graph memory) |
| 11:45-18:15 | **Build.** Lunch and mentor rounds from 13:30 |
| **18:15** | **Code freeze**, then first-round judging until 19:15 |
| 19:15-20:00 | Final pitches: the top 10 only, on stage, with Q&A from the full jury |
| 20:00-21:00 | Winners and networking |

Luma has an older, shorter version: 09:00 breakfast, 11:00 partner sessions, 11:45 build, 19:00 announcements, 21:00 close.

## Demo and submission format (from Hack Hub UI strings)
- **Round 1, the table round (18:15):** "Judges visit every table: a **2 min demo, then 1 min of questions**. This round picks the top 10." Your table demo decides whether you reach the final.
- **Round 2 (19:15):** the top 10 pitch on stage to the full jury, with Q&A. The pitch length is **UNVERIFIED**.
- **Hack Hub submission form** (`PUT /api/team/submission`, body `{summary, repo_url, video_url}`). There are 3 required parts plus an optional deck:
  1. **Summary:** max 600 characters. "What it does, who it is for, and how the agents do the work. Three or four sentences."
  2. **GitHub repo URL:** placeholder `github.com/team/project`.
  3. **Demo video (2 minutes max):** a link to Loom, an unlisted YouTube video or Drive. "Explain what you built and show it working."
  4. **Deck PDF (optional):** up to 25 MB (`POST /api/team/deck`).
- **Deadline:**
  - "Anyone in your team can edit until code freeze." The deadline comes from the server (`submit_deadline`) and the default label is "Closes at code freeze", i.e. **18:15**.
  - A team must be created in the Hub and approved by a host before judging.
- **Hub sign-in:** a 6-digit email code sent to "the email you registered with on Luma" (`/auth/start`, `/auth/verify`). Anyone not registered gets the `not_builder` error.

## Judging criteria
- **No explicit criteria or weights are published (UNVERIFIED).**
- **Jury (site.json):**
  - Bahadır Eyuboğlu and Daniel Javadinejad (Consumer Labs)
  - Zuber Seth (Creia)
  - Sami El Houcheimi (Stealth)
  - Natalie Chan (Project A, investor)
  - Hüseyin Gayıran (VASA)
  - Ben Greenberg (Aglide)
  - Sami Ansari (PolyAI)
- **Luma's jury list differs:** it also names George Nichkov (Taxnova), Oliver Miller (Contour) and Yusufhan Kırçova (Seamflow), and omits Sami Ansari.
- **Signals I inferred from the challenge text:**
  - **Show it working end to end.** The Free for all text says "something you can show working by the end of the day".
  - **Agents run the operation, a human stays in charge.** Luma's Generative media brief says "from brief to finished content". The site's fallback text says "Show the pipeline end to end, from brief to post, and how a person stays in charge of taste".
  - **Enterprise only:** keep a record of why every decision was made.

## Challenges and tracks
- **Enterprise.** Partners: Seamflow (Compliance angle), Consumer Labs (Consumer angle), PolyAI. "Every rule, every approval, every handoff. Agents do the work. A person signs."
- **Generative media.** Partner: fal. Angles: Voice (PolyAI) and Design (VASA). "Image, voice, design. Made by agents. Invent what comes next."
  - **This is the best fit for Darwin Studio,** an agentic ad-concept pipeline from brief to finished creative.
  - The fallback text explicitly names "product shots, ads, explainers or a full campaign, generated, checked against the brand and published".
- **Built world** (Luma calls it "Heavy industry"). Partner: TuringDB, plus Seamflow on Luma. Construction, manufacturing, energy, logistics.
- **Free for all.** "No brief. No rules. Surprise us." The only condition is that agents run it.

## Prizes
- **Overall winners:** an unspecified cash prize ("£££"), plus a 1-year Ramen Space (Ramen Club) coworking membership in Dalston, one day a week for each team member.
- **Best generative media project:** $1,000 in fal credits for the winning team.

## Credits for every accepted builder

| Partner | site.json (current) | Luma (older) |
|---|---|---|
| PolyAI | $100 credits | $100 |
| Modal | **$80** credits | **$85** |
| fal | $20 credits | $20 |
| Firecrawl | **10,000 credits**, "Code shared with accepted builders" | not listed |
| brox.ai | **£50** for a short survey, plus digital-twin platform access | $50 cash, plus platform access |
| VASA | **1 month** Inspiration/PANO Pro (design reference library plus MCP) | **3 months** of Pano MCP Pro |
| TuringDB | not in the prizes list | Community Version access plus datasets for your agents |

**How to claim:**
- Sign in to the **Hack Hub** at https://orchestra.stacksquare.ai/hub/ with your Luma registration email. Open the "Perks" panel ("Partner credits for your build").
- Click **Claim** on each perk, or claim them all at once, to reveal its code or URL.
- Perks show "unlock at kickoff" until they are published. They may show "Codes are on their way", or "All codes are claimed. Ask a host at the desk."
- Each perk has its own "How to redeem" steps, which are visible only after login (**UNVERIFIED**).
- The Hub also holds the datasets, the brief, announcements and Slack contacts.

## Sponsors and partners: answers to the specific question
- **Confirmed partners:** **TuringDB**, **brox.ai** and **fal**. All three are on both Luma and site.json.
- **Firecrawl:** also confirmed. It is in the Luma partner list and site.json, with 10k credits.
- **MiroFish: NOT a sponsor.** It is absent from the Luma page, the site HTML and site.json (0 matches).
- **Other partners:**
  - Main partners: PolyAI, Modal, Consumer Labs, Seamflow, Callosum, Creia, Originator, Contour (Luma only), PerfectTed (drinks), Ramen Club
  - Design partner: VASA Works
  - Community partners: Corgi Cafe, Imperial AI Society, Claude @ Imperial (Claude Builder Club)
  - Venue partner: Entrepreneurs First

## Rules
- **Must-use tools:** none are mandated. Partner tools are optional, though they align with the tracks. The fal prize implies that a generative media entry should use fal.
- **Open source:** no requirement is stated (**UNVERIFIED**). However, the submission asks for a GitHub repo URL, so assume a repo judges can open, i.e. public or shared.
- **Pre-existing code:** no rule is published (**UNVERIFIED**). The full rules are given at the 11:00 welcome ("the day, the rules...").
- **Bring your own idea:** allowed (Free for all).

## Gotchas for Darwin Studio
1. Hard stop at **18:15 code freeze**. The summary, repo and video must be in the Hub by then.
2. Record the 2-minute demo video **before** 18:15. Show the GA loop working end to end, from brief to finished ads, with human-in-the-loop selection ("a person stays in charge of taste").
3. The live table demo is **2 min plus 1 min Q&A**. Rehearse a 2-minute flow that works offline.
4. Create the team in the Hub early; it needs host approval.
5. Claim credits in the Hub when they unlock at kickoff, especially fal ($20) and Firecrawl (10k). Codes can run out.
6. Target the **Generative media** track for the $1k fal prize. Using fal for image or video generation is the natural fit.

## Minimal snippet: read the public event config (no auth)
```python
import httpx  # pip install httpx

def get_event_config() -> dict:
    r = httpx.get("https://orchestra.stacksquare.ai/admin/public/site.json", timeout=10)
    r.raise_for_status()
    d = r.json()  # keys: partners, challenges, tracks, prizes, event, schedule, people
    return {
        "schedule": [(s["time"], s["title"]) for s in d["schedule"]],
        "partners": [p["id"] for p in d["partners"]],
        "prizes": [(p["by"], p["amount"], p["label"]) for p in d["prizes"]],
    }
```

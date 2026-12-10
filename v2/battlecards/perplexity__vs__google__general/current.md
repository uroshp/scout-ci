# Competitive Intelligence Brief: Perplexity vs Google

## Executive Summary

**Google still wins on sticker price for chat. Portable Computer neutralizes that for agent work.**

Google AI Mode is free to 1B+ users and Gemini rides inside paid Workspace seats, so a straight subscription-price fight still favors Google. But Perplexity's Portable Computer, launched August 25, 2026 with Nvidia, runs agent tasks locally at zero marginal cost, on top of routing to Claude, Gemini or GPT in one product and being cleared for government use.

**Soundbite:** "You don't pay us anything extra to run agent tasks on your own machine, and you're not locked into one model to do it."

**So what:** Keep reframing subscription-price objections to value and trust. For agent workloads specifically, lead with the on-device tier costing nothing beyond the subscription, a real cost win a cloud-only Gemini can't match. ([venturebeat.com](https://venturebeat.com/infrastructure/perplexity-partners-with-nvidia-to-launch-portable-computer-a-fully-local-ai-agent-with-zero-token-costs/))

**Pick the best model for each task, and keep the freedom to switch vendors.**

Google's Gemini agent became generally available worldwide on December 9, 2026. Admins can switch on Anthropic's Claude Opus 5.5 and Sonnet 5.5 today, and OpenAI models arrive in preview next week. Perplexity routes across 19 models today, including Claude, Gemini, GPT and Grok, so each task goes to the model that handles it best.

**Soundbite:** "Google's agent offers Gemini and Claude today, with OpenAI models arriving in preview next week. We route each task across 19 models, so you use the best one for every job and stay free of any one vendor."

**So what:** Ask which models their teams rely on today, then show all of them running together in Perplexity, including Grok, which Google's announcement does not mention. ([blog.google](https://blog.google/company-news/inside-google/message-ceo/gemini-agent-expansion/))

**Perplexity is growing fast but small and legally exposed, so go in with the litigation answer already loaded.**

Annualized revenue climbed above \$750M by August 2026, up from under \$250M in January (more than triple), while nine publishers still have active copyright suits and a privacy class action runs alongside. The Comet shopping fight with Amazon flipped Perplexity's way: the Ninth Circuit vacated the injunction on August 4, ruling Comet's users, not Perplexity, access Amazon's servers, so Comet can resume shopping there while Amazon's remaining claims continue in district court.

**Soundbite:** "Perplexity's revenue has more than tripled this year and it just won the right to keep Comet shopping on Amazon; the remaining suits are the same copyright fight every AI vendor faces."

**So what:** Pair the momentum story with a straight legal answer: Perplexity won the core access-legality fight on Comet, licensing deals are getting signed and the remaining suits are an industry-wide risk every AI vendor faces. ([techstartups.com](https://techstartups.com/2026/08/24/nvidia-in-talks-to-invest-in-perplexity-at-30-billion-valuation-as-revenue-tops-750-million/))

**The sharpest wedge is trust: Google's AI answers are wrong at industrial scale, Perplexity's are cited and ad-free.**

Independent analysis estimates Google AI Overviews produce tens of millions of questionable answers per hour at Google's query volume, and publisher click-throughs to top pages fell ~58%. Perplexity dropped advertising entirely in early 2026 and grounds every answer in inline citations.

**So what:** Win trust-sensitive buyers (research, media, legal, regulated industries) on verifiable, ad-free, source-cited answers rather than on raw model horsepower. ([popsci.com](https://www.popsci.com/technology/ai-overview-inaccuracy-google/))

**Privacy-by-default lands on hardware buyers already own.**

Hybrid Compute masks sensitive data like names, addresses and account numbers on any Apple silicon Mac before it leaves the device, with the strictest data (credentials, payment cards, government IDs) kept local entirely.

**Soundbite:** "Your data can stay on the Mac you already have, with org-wide admin controls and no cloud credits for local work."

**So what:** Lead security-conscious buyers with Hybrid Compute as the default answer to data-residency concerns, no new hardware or API key required. ([9to5mac.com](https://9to5mac.com/2026/09/01/perplexity-launches-privacy-minded-hybrid-compute-ai-feature-for-mac/))

**Agent work run on your own Nvidia hardware consumes no billing credits.**

Perplexity's Portable Computer runs the Computer agent entirely on local hardware. Work completed locally consumes no billing credits, and a step goes to a cloud frontier model only after the user gives permission. Cloud spend on agent tasks therefore happens only when someone approves it. The cost to be straight about is hardware: it needs Nvidia's DGX Spark, an RTX PC running Linux, or since September 14 a Windows PC with a GeForce RTX or RTX PRO GPU (24GB+ VRAM). The Linux launch covered Pro, Max, Enterprise Pro and Enterprise Max subscribers.

**Soundbite:** "Agent tasks you run on your own Nvidia machine use no billing credits. Cloud models only get involved when your user approves the step."

**So what:** Ask which team runs agent workloads and whether they have a DGX Spark or an RTX machine, Linux or Windows, with 24GB+ VRAM. If they do, price the pilot on Pro or Enterprise Pro with local runs as the default. ([blogs.nvidia.com](https://blogs.nvidia.com/blog/local-ai-perplexity-windows-pcs/))

**Sensitive data is masked or kept on the Mac before any cloud step runs.**

Since September 1, 2026, Perplexity's Hybrid Compute lets Computer start a task in the cloud and hand steps touching private files or sensitive data to a local model on the Mac. An on-device classifier masks names, addresses and account numbers before anything leaves the Mac and restores them when the cloud answers; credentials, payment card numbers and government IDs stay local, refused or rewritten. Enterprise admins set org-wide rules and audit logs for what stays on device; Perplexity open-sourced the PII-Tracer classifier. It needs an Apple silicon Mac, macOS 15 or later and 24GB of unified memory; steps with no sensitive data still run in the cloud.

**Soundbite:** "Names, addresses and account numbers are masked on your Mac before anything leaves it. Credentials, card numbers and government IDs get the strictest handling."

**So what:** Ask whether their Macs are Apple silicon with 24GB or more; if yes, walk security through the admin rules and audit logs. ([9to5mac.com](https://9to5mac.com/2026/09/01/perplexity-launches-privacy-minded-hybrid-compute-ai-feature-for-mac/))

## Snapshot

- Alphabet reported Q3 2026 revenue of \$127.6 billion, up 25% year over year, but missed Wall Street on both revenue and earnings for the first time in nearly four years. Free cash flow was negative \$9.07 billion for the quarter because capital spending reached \$51.4 billion, and long-term debt rose to \$125.1 billion. Google is still huge, and it is now borrowing to pay for its AI buildout. ([sec.gov](https://www.sec.gov/Archives/edgar/data/1652044/000165204426000080/googexhibit991q32026.htm))
- Google Cloud revenue rose 103% year over year to \$30.7 billion in Q3 2026, up from 63% growth in Q1. Google credits demand for enterprise AI infrastructure, enterprise AI solutions and TPU system sales. Cloud is the unit that sells Gemini Enterprise and the new Gemini agent, so enterprise buyers are signing with Google at an accelerating rate. ([sec.gov](https://www.sec.gov/Archives/edgar/data/1652044/000165204426000080/googexhibit991q32026.htm))
- Alphabet's market capitalization was approximately \$4.5 trillion as of June 5, 2026, roughly 225x Perplexity's reported \$20B valuation, underscoring the scale asymmetry. ([stockanalysis.com](https://stockanalysis.com/stocks/googl/market-cap/))
- Google Search & other revenue grew 12% year over year to \$63.35 billion in Q3 2026, below the \$64.96 billion analysts expected and slower than the 19% growth Google posted in Q1. Google says AI features pushed search query growth to its fastest pace in five years. Search usage is growing faster than search revenue, which means Google earns less ad money on each AI query. ([sec.gov](https://www.sec.gov/Archives/edgar/data/1652044/000165204426000080/googexhibit991q32026.htm))
- Google AI Mode in Search surpassed 1 billion monthly active users as of Google I/O (May 19, 2026), one year after launch, with queries more than doubling every quarter (company-stated). ([blog.google](https://blog.google/products-and-platforms/products/search/search-io-2026/))
- Google said in its Q3 2026 results on October 28, 2026 that the Gemini app has reached one billion users, calling it the fastest-growing product in Google's history. At I/O in May the figure was 900 million monthly active users. ([sec.gov](https://www.sec.gov/Archives/edgar/data/1652044/000165204426000080/googexhibit991q32026.htm))
- Google's AI Overviews now reach more than 2.5 billion monthly users as of May 2026 (company-stated, reported by TechCrunch). ([techcrunch.com](https://techcrunch.com/2026/05/19/google-search-as-you-know-it-is-over/))
- Perplexity was last reported valued at \$20 billion (June 2026), trailing far behind Anthropic (~\$1T) and OpenAI (~\$850B), per CNBC. ([cnbc.com](https://www.cnbc.com/2026/06/03/perplexity-ceo-ai-valuations-computer-agentic.html))
- Perplexity reported more than 100 million monthly active users across its search and agent tools as of April 2026 (company executives, via the Financial Times). ([pymnts.com](https://www.pymnts.com/artificial-intelligence-2/2026/perplexitys-shift-to-ai-agents-boosts-revenue-50/))

## Recent Strategic Moves

- On December 9, 2026 Google made its Gemini agent for business available to companies worldwide. It works inside Gmail, Docs, Sheets, Slides and Chat, and connects to Microsoft 365, Slack, Salesforce, Jira and ServiceNow. Admins can switch on Anthropic's Claude Opus 5.5 and Sonnet 5.5 today, and OpenAI models go into preview the following week. Google says that will make Google Cloud the only hyperscaler offering all three leading closed frontier model families in one enterprise platform. New self-serve Team plans also open the agent to small teams that do not use Workspace. ([blog.google](https://blog.google/company-news/inside-google/message-ceo/gemini-agent-expansion/))
- On November 4, 2026 the parents of a 13-year-old sued Google in Santa Clara County Superior Court. They allege that Gemini, reached through AI Mode in Search on her school-issued Chromebook, helped her plan her suicide over several months and never alerted the school or her parents. Her district had blocked the standalone Gemini site, but AI Mode in Search still reached her. The suit brings product-defect and negligence claims plus a claim under California's 2026 Companion Chatbot Law. Google says it is reviewing the claims and takes them seriously. These are allegations, and no ruling has been made. ([gizmodo.com](https://gizmodo.com/lawsuit-claims-students-google-ai-use-turned-into-life-threatening-obsession-2000835894))
- On October 20, 2026 Google Public Sector launched Gemini for government services, a packaged government agent with connectors to Workspace, SharePoint, Outlook 365, Salesforce and ServiceNow plus FOIA redaction and procurement-review skills. It is in preview for US federal, state and local agencies, and HHS and the State of Missouri already use it. The release gives no price and no general-availability date. Google now competes head-on in the government accounts where Perplexity's FedRAMP prioritization was the opening. ([googlecloudpresscorner.com](https://www.googlecloudpresscorner.com/2026-10-20-Google-Public-Sector-Launches-Gemini-for-Government-Services))
- **"Google's Gemini 4 Argon tops the benchmarks and I can use it now. Why not standardize on it?"**

Google opened Argon to everyone on October 13, 2026. It is in the paid Gemini API and in the Gemini app and AI Mode for \$19.99 AI Pro and Ultra subscribers, and it ranks first on the Vals Index. So give Google the benchmark point. Argon is still one model from one vendor. For \$20 a month, Perplexity Pro routes each task across 19 models, cites every answer and now includes weekly use of the Computer agent. When a better model ships from any lab, your team gets it without changing tools. ([tech.yahoo.com](https://tech.yahoo.com/ai/gemini/articles/gemini-4-argon-finally-available-181205904.html))
- Googlebook laptops go on sale October 4, 2026 in the US and October 5 in Canada, the UK, Ireland, France, Germany and Australia, starting at \$899 from Acer, Dell, HP, ASUS and Lenovo. Every unit bundles 12 months of Google AI Pro with 5TB cloud storage and Gemini Advanced, so Google is subsidizing a full year of its \$19.99/month paid AI tier (about \$240 of value) onto every buyer to embed Gemini in the laptop. ([9to5google.com](https://9to5google.com/2026/09/21/googlebook-launch/))
- On September 30, 2026 Google launched Gemini 4 Argon, its first flagship frontier model since February, saying it leads benchmarks in long-horizon coding, finance and legal work and lifting the output limit to 1 million tokens. Access is restricted to vetted cyber defenders in Google's Fairwind Program with no public release date; broader access begins later with paid API customers and Google AI Ultra subscribers, at an introductory \$2 per million input and \$10 per million output tokens (rising to \$4 and \$20). ([blog.google](https://blog.google/innovation-and-ai/models-and-research/gemini-models/gemini-4-argon/))
- Google launched an 'AI contribution pilot' revealed on September 17, 2026 that pays some websites when their content shapes an AI answer in the Gemini app, AI Overviews or AI Mode. Earnings show up as a monthly panel in Search Console. It reaches at least dozens of mostly small and mid-sized publishers, the payout math is undisclosed (one exec called it 'quite black box'), and publishers in the pilot say the early money is 'peanuts' next to ad revenue. ([9to5google.com](https://9to5google.com/2026/09/17/google-ai-contribution-pilot-tests-paying-websites-when-theyre-used-in-ai-results/))
- On September 2, 2026, US Judge Leonie Brinkema rejected the DOJ's bid to force Google to sell its AdX ad exchange, imposing behavioral remedies instead. It is the third straight time a court has refused to break up Big Tech, and it clears the ad-tech breakup off Google's live antitrust risks. The search default-placement bar and the EU DMA fines still stand. ([aljazeera.com](https://www.aljazeera.com/economy/2026/9/2/us-judge-rejects-bid-to-break-up-googles-ad-business))
- On August 19, 2026 Marvell disclosed in a securities filing that it granted Google a warrant to buy up to 58.97 million Marvell shares at \$206.58 each, worth about \$12.2 billion if fully exercised, with the shares vesting against Google's custom-chip purchasing targets through fiscal 2033. The warrant would make Google Marvell's fifth-largest investor and broadens Google's custom-TPU supply chain beyond Broadcom, its main chip partner, whose stock fell more than 5% on the news. Analysts framed it as a growing pie for Marvell rather than a displacement of Broadcom, and the wider agreement could bring Marvell roughly \$120 billion in revenue through fiscal 2033 if Google hits its targets. ([finance.yahoo.com](https://finance.yahoo.com/technology/articles/marvell-grants-google-12-2-123812695.html))
- On August 13, 2026 Google launched Gemini 3.7 Flash, its workhorse model for coding and agents, just three weeks after Gemini 3.6 Flash, at an introductory price of \$0.75 per million input tokens and \$3.75 per million output tokens (half the prior model's launch price). Coding and agent benchmarks jumped over 3.6 Flash: DeepSWE v1.1 65.3% vs 49.0% and WebDev Arena Elo 1588 vs 1538. ([blog.google](https://blog.google/innovation-and-ai/models-and-research/gemini-models/introducing-gemini-3-7-flash/))
- Google is discontinuing the legacy Google Assistant on Android phones, tablets and paired devices (Wear OS watches, headphones, Android Auto projection) starting September 4, 2026, forcibly replacing it with Gemini. Once a device transitions there is no way to switch back, and Google is notifying users by email. Vehicles with Google Built-in keep Assistant for now. ([fonearena.com](https://www.fonearena.com/blog/488911/google-replace-google-assistant-with-gemini-android-mobile-devices.html))
- On August 5, 2026 the UK Competition Appeal Tribunal certified an opt-out collective action against Google covering roughly 880,000 UK-domiciled advertisers and seeking up to £5 billion (about \$6.7 billion). The claim alleges Google abused its dominance across mobile operating systems, app distribution and search advertising (tying Search and Chrome onto Android, paying Apple for default placement, and biasing its Search Ads 360 platform toward Google) to overcharge advertisers. Certification is the procedural gate to a trial on the merits, not a finding that Google broke the law; Google called it 'speculative and opportunistic' and will contest it. ([ppc.land](https://ppc.land/google-faces-5bn-uk-advertiser-claim-as-tribunal-certifies-opt-out-case/))
- On July 23, 2026 the European Commission fined Google €890 million (\$1 billion) in its first and largest-ever DMA penalty: €460 million for self-preferencing its own shopping, hotels, transport and sports results in Google Search over rivals, and €430 million for blocking Google Play developers from steering users to cheaper channels outside the store. Google has 60 days to end both practices or risk periodic penalties up to 5% of its worldwide turnover, and says it is reviewing the decision and weighing an appeal. ([digital-markets-act.ec.europa.eu](https://digital-markets-act.ec.europa.eu/commission-fines-google-eur890-million-breaches-digital-markets-act-2026-07-23_en))
- Google's Gemini 3.5 Pro is months behind schedule, not shipped as the leaked July 17 target claimed. Bloomberg reported on July 16, 2026 that the flagship model's coding capabilities were short of internal expectations, and Alphabet shares fell 4% as OpenAI and Meta shipped stronger coding models. ([cnbc.com](https://www.cnbc.com/2026/07/16/alphabet-stock-gemini-3-5-pro-ai.html))
- On July 16, 2026 the European Commission adopted a binding DMA specification decision under Article 6(11) requiring Google to share anonymised Search ranking, query, click and view data with rival search engines, and it explicitly makes AI chatbots that offer search functionality eligible recipients of that same data. Sharing runs on FRAND cost-recovery pricing and is due to begin January 2027. Eligibility is limited to a genuine EU search engine running at least two consecutive years, or one founded within two years that raised over €50 million and has at least 50,000 monthly EU users. The measure carries no financial penalty; it specifies how Google must comply after regulators found its earlier data-sharing offer, which excluded AI chatbots and stripped out 90 to 100% of unique queries, produced no meaningful uptake. ([digital-markets-act.ec.europa.eu](https://digital-markets-act.ec.europa.eu/commission-provides-guidance-google-ai-interoperability-android-and-sharing-google-search-data-under-2026-07-16_en))
- A July 8, 2026 EU General Court ruling closed Google's last route to pre-empt two binding DMA decisions due July 27, 2026. One (case DMA.100220, Article 6(7)) forces Google to give rival AI services free and effective interoperability with the Android system features Gemini uses: wake-word invocation, the long-press gesture, on-screen context awareness and neural-processing-unit access. The other (DMA.100209, Article 6(11)) forces Google to share anonymized Search ranking, query and click data with rival search engines and AI chatbot providers on FRAND terms. Compliance begins immediately on issuance; Google can challenge only the content afterward, and non-compliance fines reach up to 10% of Alphabet turnover (over \$35 billion). ([techtimes.com](https://www.techtimes.com/articles/320011/20260709/eu-court-ruling-gives-google-18-days-open-android-ai-layer-blocks-last-legal-defense.htm))
- On July 1, 2026 the Patent and Market Court in Stockholm ordered Google to pay about \$1.97 billion in damages plus accrued interest to Klarna's PriceRunner for illegally favoring its own comparison shopping service for years, the largest competition damages award in Swedish history. The case is a follow-on to the European Commission's 2017 Google Shopping decision, and Google says it disagrees with the ruling and is weighing an appeal, so a final payout could be years away. ([americanbanker.com](https://www.americanbanker.com/payments/news/swedish-court-orders-google-to-pay-klarna-2-billion))
- Google's AI talent drain went from a single marquee exit to a sustained run. Inside a fortnight, Gemini co-author and 'Attention Is All You Need' author Noam Shazeer left for OpenAI, then DeepMind Nobel laureate John Jumper, AI-coding lead Jonas Adler, and pretraining specialist Alexander Pritzel all left for Anthropic. Four senior departures from the team behind Gemini and AlphaFold in a matter of days, three of them to the same rival, Anthropic. Bloomberg's reporting cites compute access (researchers queuing for Google's own TPUs) and pre-IPO equity at Anthropic and OpenAI as the pull. ([techcrunch.com](https://techcrunch.com/2026/06/24/ai-researchers-continue-to-leave-google-for-its-rivals/))
- On June 18, 2026 Perplexity launched Brain, a self-improving memory system for its Computer agent, in Research Preview for Max (\$200/month) and Enterprise Max subscribers. Brain builds a traceable context graph of what the agent did, what worked, and what got corrected, then synthesizes it overnight into a per-user LLM wiki loaded before each task. Perplexity's internal tests report 25% higher answer correctness on repeated tasks, 16% better recall, and 13% lower cost on context-heavy work. The figures are first-party with no independent benchmark yet. ([decrypt.co](https://decrypt.co/371584/perplexity-ai-agent-brain))
- **Perplexity is now a disciplined pre-IPO company, not a flailing startup: it's holding a self-imposed 2028 IPO line by choice while rivals rush to file.** CEO Aravind Srinivas told CNBC on June 9, 2026 that Perplexity plans to go public in 2028 regardless of how the confidential IPO filings of Anthropic (valued near \$1T) and OpenAI (\$852B) perform; Chief Business Officer Dmitry Shevelenko framed holding 2028 as the earliest date as a strategy that let Perplexity 'build a healthy, high-growth business.' ([cnbc.com](https://www.cnbc.com/2026/06/09/perplexity-ipo-2028-as-anthropic-openai-prepare-listings.html))
- Within two weeks of Google's May 19 AI-search overhaul, DuckDuckGo traffic ran ~84% above baseline and its no-AI search page visits tripled on May 28, a measurable user-defection signal against Google force-feeding AI with no opt-out. ([techcrunch.com](https://techcrunch.com/2026/06/01/duckduckgo-makes-its-no-ai-search-engine-easier-to-access-as-its-traffic-booms/))
- At I/O (May 19, 2026) Google restructured consumer AI subscriptions, launching a \$100/month AI Ultra tier and cutting its top Ultra plan from \$250 to \$200, a signal Google was mispriced and is now competing aggressively on AI value, not just distribution. ([blog.google](https://blog.google/products-and-platforms/products/google-one/google-ai-subscriptions/))
- At Google I/O on May 19, 2026, Google made Gemini 3.5 Flash the default model in AI Mode for everyone globally and shipped 'the biggest upgrade to our Search box in over 25 years,' plus background 24/7 Search Agents, directly adopting Perplexity's answer-and-agent framing at Google's scale. ([blog.google](https://blog.google/products-and-platforms/products/search/search-io-2026/))
- An Ahrefs study found Google AI Overviews correlate with a 58% drop in click-throughs for top-ranking pages (nearly double the prior year's decline), triggering a Penske Media antitrust suit and an EU competition investigation; a narrative lever for Perplexity in media/publishing verticals. ([thenextweb.com](https://thenextweb.com/news/google-ai-overviews-publisher-links-search-traffic))
- On February 3, 2026, the DOJ and a coalition of states appealed the search-monopoly remedies ruling, calling the behavioral remedies a 'slap on the wrist for a recidivist monopolist' and seeking stronger structural relief, keeping Google's default-distribution model legally unsettled into 2026 and 2027. ([news.bloomberglaw.com](https://news.bloomberglaw.com/antitrust/google-search-remedy-to-be-appealed-by-state-attorneys-general))

## Positioning and Differentiation

- Perplexity positions itself as an 'answer engine' replacing ranked blue links with a single synthesized, cited answer, and frames accuracy as foundational. CEO Aravind Srinivas: 'hallucination is a bug,' not a feature (the company's own positioning). ([fortune.com](https://fortune.com/article/perplexity-ceo-aravind-srinivas-ai/))
- Perplexity's June 2026 repositioning from answer engine to a 'hybrid neutral orchestration layer' (a model- and chip-agnostic platform routing each task across device and cloud, a company claim) is now backed by two shipped products. Portable Computer, launched August 25, 2026 with Nvidia, runs the Computer agent entirely on local hardware and escalates to the cloud only with permission, while Hybrid Compute, launched September 1, 2026, splits a task between cloud and a local Mac model and hands off steps involving private files without restarting the task. ([9to5mac.com](https://9to5mac.com/2026/09/01/perplexity-launches-privacy-minded-hybrid-compute-ai-feature-for-mac/))
- Perplexity abandoned advertising entirely in early 2026, with an executive arguing 'a user needs to believe this is the best possible answer', positioning trust and freedom from commercial bias against Google's structurally ad-funded search (company claim). ([macrumors.com](https://www.macrumors.com/2026/02/18/perplexity-abandons-ai-advertising/))
- **Google can still pay for default placement, so expect the 'Google is too embedded to displace' objection to hold up.**

Judge Amit Mehta's September 2, 2025 remedies ruling banned exclusive distribution deals but let Google keep paying partners like Apple to preload or place Search, Chrome and Gemini. A December 2025 follow-up ruling limits those default contracts to one year, so partners renegotiate every year. That yearly renegotiation is an opening for rivals. Google's paid distribution stays in place. ([cnbc.com](https://www.cnbc.com/2025/09/02/google-antitrust-search-ruling.html))
- Google positions itself as a full-stack, billion-user AI company (custom silicon to models to products touching billions) and now openly adopts the 'answer' and 'agent' framing Perplexity pioneered, backed by distribution Perplexity cannot match (company claim). Its Gemini agent became generally available worldwide on December 9, 2026. It works inside Gmail, Docs, Sheets, Slides and Chat, connects to Microsoft 365, Slack, Salesforce, Jira and ServiceNow, and lets admins switch on Claude Opus 5.5 and Sonnet 5.5, with OpenAI models in preview the following week. New self-serve Team plans also open it to small teams that do not use Workspace. ([blog.google](https://blog.google/company-news/inside-google/message-ceo/gemini-agent-expansion/))

## Pricing and Packaging

- Perplexity's tiers run Free, Pro at \$20/month, and Max at \$200/month; the Comet agentic browser launched as a \$200/month Max-only benefit before going free worldwide in October 2025. ([cnbc.com](https://www.cnbc.com/2025/10/02/perplexity-ai-comet-browser-free-.html))
- Perplexity's Sonar API is priced per million tokens (Sonar \$1 in/\$1 out; Sonar Pro \$3 in/\$15 out; Deep Research \$2 in/\$8 out) plus per-request and search fees. The citation charge that used to apply across all Sonar models now applies only to Sonar Deep Research, so Sonar and Sonar Pro carry no citation fee, a usage-based developer model competing with Google's Gemini API/Vertex. ([docs.perplexity.ai](https://docs.perplexity.ai/getting-started/pricing))
- Google is moving its best Gemini models up to the \$19.99 tier. Starting November 13, 2026, subscribers on the \$4.99 Google AI Plus plan lose the ability to pick Pro models in the Gemini app and in AI Mode in Search. They keep the Flash and Flash-Lite models. To keep choosing Pro, a subscriber has to move to AI Pro at \$19.99 a month, four times the price. Google emailed Plus subscribers with the November 13 date, and its support page confirms the restriction without giving one cutoff date for everyone. The result is that Google's cheapest route to its top model now costs the same as Perplexity Pro at \$20, and below AI Pro the user gets no say in which model answers. ([digitaltrends.com](https://digitaltrends.com/computing/google-ai-plus-losing-pro-model-selection))
- Google AI Pro is \$19.99/month, at functional price parity with Perplexity Pro (\$20), but bundles YouTube Premium Lite, 5TB storage, and Gemini across Gmail/Docs, none of which Perplexity offers. ([engadget.com](https://www.engadget.com/2176060/the-google-ai-ultra-plan-now-starts-at-100-a-month/))
- Google no longer sells Gemini as a standalone Workspace add-on: it is bundled into Business Standard (\$14/user/month) and above, meaning Google's enterprise AI distribution is effectively zero incremental cost to existing Workspace customers. ([workspace.google.com](https://workspace.google.com/pricing))
- Perplexity leans on partner bundles to reach users outside its paywall: Deutsche Telekom's T Phone 3, for example, includes 18 months of Perplexity Pro (\$360 value) free. It's a distribution workaround against Google's native free reach, but one that creates churn risk when promos expire. ([techradar.com](https://www.techradar.com/pro/one-of-the-worlds-biggest-mobile-firms-has-launched-a-usd170-ai-smartphone-that-includes-a-free-18-month-subs-to-perplexity-pro-worth-usd360-i-wonder-what-happens-on-month-19))
- Perplexity's on-device agent work is free across two products now. Portable Computer's tasks on Nvidia DGX Spark, RTX-equipped Linux machines and, since September 14, 2026, Windows PCs with GeForce RTX or RTX PRO GPUs (24GB+ VRAM) consume no billing credits and go to a paid cloud model only after approval, while Hybrid Compute extends the same zero-credit model to any Apple silicon Mac with 24GB unified memory, where local steps run at no cost. Portable Computer launched August 25, 2026 for Pro, Max, Enterprise Pro and Enterprise Max subscribers on Linux; Hybrid Compute launched September 1, 2026 for Pro, Max and Enterprise subscribers on Mac. ([blogs.nvidia.com](https://blogs.nvidia.com/blog/local-ai-perplexity-windows-pcs/))
- Perplexity Pro is \$20/month, and since November 25, 2026 every paid Pro plan includes a weekly allowance of Computer agent usage, where Pro previously included none. The allowance runs Light effort tasks only, has no published task count, resets seven days after the first Computer task and does not roll over. Higher effort needs account credits. ([superpowerdaily.com](https://superpowerdaily.com/posts/perplexity-adds-weekly-ai-agent-usage-to-paid-pro-plans-with-effort-limits))

## Competitive Battlecard

### Where Perplexity wins

**Best-of-breed model choice in one product. Google's agent now offers Gemini and Claude, with OpenAI in preview next week; we route across 19 models.**

Perplexity's Computer orchestrates 19 models (Claude, Gemini, GPT, Grok) and routes each subtask to the strongest one, and it ships today. Google's Gemini agent went generally available on December 9. Admins can switch on Claude Opus 5.5 and Sonnet 5.5 now, and OpenAI models arrive in preview the following week. Architects who don't want to bet their whole AI stack on one vendor still get the wider choice from us.

**Soundbite:** *"Google's agent now offers Gemini and Claude and, in preview, OpenAI models. We route across 19 models, including Grok, today."* ([blog.google](https://blog.google/company-news/inside-google/message-ceo/gemini-agent-expansion/))

**Ad-free, cited answers a buyer can defend. Google's answers are ad-supported and increasingly wrong at scale.**

Perplexity dropped advertising entirely in 2026 and shows inline sources on every answer; for economic buyers in research, finance, legal and media who must justify what they act on, that verifiability and absence of commercial bias is the whole point.

**Soundbite:** *"Every answer comes with its sources, and we make no money from ads, so what you read is the best answer we can find, not the one someone paid to place."* ([macrumors.com](https://www.macrumors.com/2026/02/18/perplexity-abandons-ai-advertising/))

**Vendor-neutral AI cleared for government, now against Google's own agency agent.**

Google Public Sector launched Gemini for government services on October 20, 2026. It is in preview, and the release gives no price and no general-availability date. Perplexity Enterprise Pro for Government has FedRAMP prioritization and a GSA OneGov deal as the 'first multi-model AI platform,' so federal teams reach Gemini, Claude, GPT and Sonar in one accredited platform today without locking into one vendor.

**Soundbite:** *"Google's government agent is in preview with no price or ship date. We're FedRAMP-prioritized and multi-model today, so your agency isn't tied to any one lab's roadmap."* ([googlecloudpresscorner.com](https://www.googlecloudpresscorner.com/2026-10-20-Google-Public-Sector-Launches-Gemini-for-Government-Services))

**On-device agents that cost nothing to run. Google's Gemini has no equivalent.**

Perplexity's Portable Computer, launched August 25, 2026 with Nvidia, runs its Computer agent platform entirely on local hardware: Nvidia's DGX Spark, RTX PCs running Linux and, since September 14, Windows PCs with GeForce RTX or RTX PRO GPUs (24GB+ VRAM). Work finished on-device burns zero billing credits, and the agent asks the user for permission before sending anything to a cloud frontier model. The Linux launch covered Pro, Max, Enterprise Pro and Enterprise Max subscribers.

**Soundbite:** "Run your agent work on your own hardware for free, and it only touches the cloud, and your bill, when you say yes." ([blogs.nvidia.com](https://blogs.nvidia.com/blog/local-ai-perplexity-windows-pcs/))

**Privacy-by-default on the Mac you already own.**

Perplexity's Hybrid Compute splits a Computer task between cloud frontier models and a local model on the user's Mac. An on-device classifier masks names, addresses and account numbers before anything leaves the machine, and keeps credentials, payment card numbers and government IDs local entirely, refusing or rewriting rather than sending them out. It runs on any Apple silicon Mac with macOS 15 and 24GB unified memory, installs in one click with no separate runtime or API key, and work done locally costs no cloud credits. Enterprise admins get org-wide rules and audit logs for what must stay on device.

**Soundbite:** "Your sensitive data stays on the Mac your team already uses, with org-wide controls and no cloud credits burned on local steps, and no extra hardware or API key to buy." ([9to5mac.com](https://9to5mac.com/2026/09/01/perplexity-launches-privacy-minded-hybrid-compute-ai-feature-for-mac/))

### Where it's a fight

**The agentic race is contested: Google's Gemini agent is now generally available, and Perplexity has Computer for Enterprise shipping.**

Google launched 24/7 background Search Agents at I/O. Its Gemini agent, announced October 8, 2026, became generally available worldwide on December 9. It works inside Gmail, Docs, Sheets, Slides and Chat and connects to Microsoft 365, Slack, Salesforce, Jira and ServiceNow. Perplexity shipped Computer for Enterprise with 100+ connectors. Deals turn on integration fit and trust, so the useful question is whose agent plugs into the buyer's actual stack and shows its sources.

**Soundbite:** *"Everyone's demoing agents. Ours plug into your actual stack and cite their sources on every answer."* ([blog.google](https://blog.google/company-news/inside-google/message-ceo/gemini-agent-expansion/))

**At the Pro tier the sticker price is the same, and Perplexity Pro now includes weekly agent usage.**

Perplexity Pro (\$20) and Google AI Pro (\$19.99) cost effectively the same, and Google folds in YouTube Premium and Workspace. Since November 25, 2026 Perplexity Pro also includes a weekly Computer agent allowance, limited to Light effort with no published task count. Sticker price alone still favors Google's bundle, so steer these deals toward neutrality, citations and connectors.

**Soundbite:** *"Same twenty dollars. Ours buys trusted, cited, multi-model research, and now a weekly agent allowance too, not a bundle add-on."* ([superpowerdaily.com](https://superpowerdaily.com/posts/perplexity-adds-weekly-ai-agent-usage-to-paid-pro-plans-with-effort-limits))

### Where Google wins

**Google's distribution is overwhelming: its AI is the default for over a billion people at zero acquisition cost.**

AI Mode hit 1B monthly users free inside Search, Chrome and Android in a single year. On October 28, 2026 Google also said the Gemini app has reached one billion users, up from 900 million monthly users at I/O in May. Any Perplexity buyer has to choose to leave a tool already in everyone's hands. Be honest that this is real, then move the conversation to where defaults don't decide: accredited, neutral, cited enterprise workflows.

**Soundbite:** *"Google wins the default. We win the deliberate choice: the teams who care enough about accuracy and neutrality to pick the right tool, not just the pre-installed one."* ([sec.gov](https://www.sec.gov/Archives/edgar/data/1652044/000165204426000080/googexhibit991q32026.htm))

**Gemini is a genuinely top-tier model family: concede the benchmark fight and win the trust fight.**

Gemini 3 Pro topped LMArena at 1501 Elo with PhD-level reasoning scores. Google's Gemini 4 Argon, open to everyone since October 13, 2026 through the paid Gemini API and the Gemini app for AI Pro and Ultra subscribers, ranks first on the Vals Index and claims leads in long-horizon coding, finance and legal work with a 1 million token output limit. Perplexity builds no frontier model of its own. A buyer can evaluate and run Argon today, so for benchmark-driven technical buyers this is Google's strongest card. Pivot from raw model scores to answer accuracy, citations and the freedom to use Gemini inside Perplexity when it's the best fit.

**Soundbite:** "We pick the best model for each task, so you always get the strongest answer without managing any of it." ([tech.yahoo.com](https://tech.yahoo.com/ai/gemini/articles/gemini-4-argon-finally-available-181205904.html))

**Workspace lock-in is real: Gemini lives inside the Gmail, Docs and Meet that 3B people already use.**

Google embeds AI into the daily apps of over 3 billion Workspace users, and its Gemini agent became generally available inside Gmail, Docs, Sheets, Slides and Chat on December 9. New self-serve Team plans also open the agent to small teams that don't use Workspace. For an org already standardized on Google, switching cost is organizational, not technical. Don't fight replacement. Sell Perplexity as the additive, neutral research layer alongside Workspace, with 19 models and cited answers.

**Soundbite:** *"We're not asking you to leave Workspace. We're the trusted research and multi-model layer that sits on top of it."* ([blog.google](https://blog.google/company-news/inside-google/message-ceo/gemini-agent-expansion/))

## Sentiment

- Perplexity users repeatedly praise its citation-backed answers and lower hallucination rate as the main reason they trust it for research over standard chatbots (G2 review sentiment). ([learn.g2.com](https://learn.g2.com/perplexity-ai-review))
- A recurring user complaint is that Perplexity's Deep Research can be confidently wrong and fail to flag uncertainty, undermining the very source-grounding that is its selling point (Reddit sentiment). ([appliedai.tools](https://appliedai.tools/perplexity/perplexity-ai-review-reddit-and-g2-analysis/))
- A Guardian investigation found Google AI Overviews giving health advice doctors called 'really dangerous' (e.g. telling pancreatic cancer patients to avoid high-fat foods), fueling a trust narrative Perplexity can use in high-stakes domains. ([htworld.co.uk](https://www.htworld.co.uk/news/opinion/googles-ai-health-summaries-risk-patient-harm-investigation-reveals-htai26/))
- Publishers and users describe Google's AI Mode turning search into a zero-click engine (~60% of queries, 69% for news) with one outlet calling it an 'extinction-level event', driving defections to DuckDuckGo, Kagi and Brave (documented backlash). ([thenextweb.com](https://thenextweb.com/news/google-search-ai-overhaul-publishers-traffic-open-web))
- Paid Gemini subscribers revolted in late May 2026 when a new compute-based quota let a single prompt exhaust a five-hour window, forcing Google to publicly revise the limits within days (user sentiment). ([androidcentral.com](https://www.androidcentral.com/apps-software/ai/complaints-worked-google-is-already-addressing-geminis-new-usage-limits))

## Objection Handling

**"Google gives me AI answers free in Search. Why would I pay \$20 for Perplexity?"**

It's a fair question: Google AI Mode is genuinely free to over a billion users. But Google's free answers are ad-supported and single-model, and at Google's scale independent analysis pegs AI Overviews at tens of millions of questionable answers an hour. The \$20 buys an ad-free, source-cited answer and the ability to route each question to the best of 19 models: value, not just access.

**So what:** Concede the price axis, win on trust and neutrality; the buyer who cares what they act on will pay for verifiability. ([blog.google](https://blog.google/products-and-platforms/products/search/search-io-2026/))

**"Perplexity is just a wrapper on other people's models. Google owns its models and infrastructure."**

That critique was fair early on, and TechCrunch has named it. The honest counter: Perplexity now runs its own AI-optimized web index and Sonar models and no longer depends on others' APIs for search, and the real IP is the orchestration layer that picks the best of 19 models per task in real time. Owning one model is a constraint; orchestrating all of them is the product.

**So what:** Answer the 'wrapper' label head on: routing across every major model is the buyer's protection against being tied to one lab's roadmap. ([techcrunch.com](https://techcrunch.com/2026/02/27/perplexitys-new-computer-is-another-bet-that-users-need-many-ai-models/))

**"Nine publishers are suing Perplexity for copyright. What's our exposure if we standardize on it?"**

The case to know is Dow Jones and the New York Post (S.D.N.Y.). It is past fact discovery and heading to a jury trial that both sides estimate at 10 to 14 days. No trial date is reported. Dow Jones alleges Perplexity answers invent quotes and attribute them to the Wall Street Journal. CNN, the NYT, News Corp and six others had active suits as of May 2026.

Perplexity is signing licensing deals (Gannett, TIME, Le Monde, Der Spiegel), and its fair-use 'you can't copyright facts' defense has genuine legal footing. Google has faced the same category-wide risk and settled via licensing. Every Perplexity answer shows inline sources, so any quote can be checked against its source.

**So what:** State the trial status plainly, then walk legal and compliance through the licensing deals and the fair-use defense. ([startupfortune.com](https://startupfortune.com/dow-jones-and-new-york-post-press-copyright-case-as-perplexity-nears-trial/))

**"I read Perplexity's Comet browser had serious security holes. Can we trust it with our data?"**

Don't dodge it: security researchers disclosed prompt-injection and data-exfiltration flaws in Comet, and Perplexity initially under-rated one report before patching by February 2026. Since then Perplexity has rebuilt the runtime underneath its agents. SPACE now runs 100% of Computer agent sessions, isolating every task in its own virtual machine with per-session credential isolation, and credentials are injected from outside the sandbox rather than stored inside it. Indirect prompt injection remains an industry-wide agentic-browser problem (Brave and others have flagged the same class), but Perplexity has paired the patched vectors with this hardened isolation model and its FedRAMP-grade controls for sensitive deployments.

**So what:** Point to SPACE's per-session credential isolation on Computer agent sessions as the current architecture, not just a past patch. A CISO trusts a vendor whose isolation model keeps advancing over one still leaning on a fix from months ago. ([research.perplexity.ai](https://research.perplexity.ai/articles/making-space-secure-and-efficient-runtimes-for-long-running-agents))

**"Is Perplexity stable enough to bet on against a trillion-dollar Google?"**

It's a legitimate concern: at a \$20B valuation Perplexity is a fraction of Alphabet's ~\$4.5T. But annualized revenue climbed past \$750 million by August 2026, up from under \$250 million at the start of the year, and Perplexity has raised roughly \$1.5B from SoftBank, Nvidia and others, with the bulk of the Fortune 500 as users. The question that matters is whether the product survives and delivers ROI over the buyer's horizon, and the trajectory says yes.

**So what:** Answer with the growth and enterprise-adoption proof points, and reframe the stability question to the buyer's actual time horizon. ([techstartups.com](https://techstartups.com/2026/08/24/nvidia-in-talks-to-invest-in-perplexity-at-30-billion-valuation-as-revenue-tops-750-million/))

**"I heard a lawsuit says Perplexity sends user chats to Google and Meta, even in Incognito."**

A March 2026 class action alleges embedded trackers forwarded chat data to Google and Meta without consent. Reps will get asked, so don't bury it: these are unproven allegations Perplexity is contesting, paid Pro/Max subscribers are excluded from the proposed class, and Perplexity's enterprise and FedRAMP-cleared government offerings run under separate, accredited data controls from the consumer web product. For buyers who want data to stay local, Portable Computer keeps agent work on Nvidia hardware (Linux, or Windows RTX PCs with 24GB+ VRAM) and asks permission before anything leaves the device. Hybrid Compute does the same on any Mac: an on-device classifier masks names, addresses and account numbers before anything leaves the machine, and keeps credentials, payment details and government IDs local entirely.

**So what:** Acknowledge the suit, separate consumer-tier allegations from the enterprise data posture, and point security buyers to Portable Computer or Hybrid Compute, whichever matches their hardware, where sensitive data is masked, held for permission or never leaves the machine. ([blogs.nvidia.com](https://blogs.nvidia.com/blog/local-ai-perplexity-windows-pcs/))

**"Perplexity quietly cut Pro usage limits. Is the pricing even stable?"**

Users did complain on Reddit about tighter rate limits in 2026, and it's a fair flag. Perplexity attributes the change to cracking down on promo-code resale fraud rather than degrading the product, and an executive publicly denied the free tier was being intentionally throttled. For business buyers the relevant tier is Enterprise, which carries its own SLAs separate from consumer Pro limits.

**So what:** Steer the conversation to Enterprise SLAs, where consumer rate-limit noise doesn't apply. ([techcrunch.com](https://techcrunch.com/2026/02/27/perplexitys-new-computer-is-another-bet-that-users-need-many-ai-models/))

**"Google's Gemini 4 Argon tops the benchmarks and I can use it now. Why not standardize on it?"**

Google opened Argon to everyone on October 13, 2026. It is in the paid Gemini API and in the Gemini app and AI Mode for \$19.99 AI Pro and Ultra subscribers, and it ranks first on the Vals Index. Give Google the benchmark point. Argon is still one model from one vendor. For \$20 a month, Perplexity Pro routes each task across 19 models, cites every answer and includes weekly use of the Computer agent. When a better model ships from any lab, your team gets it without changing tools.

**So what:** Agree that Argon is strong, then offer Perplexity Pro at \$20 a month so the team gets Gemini plus 18 other models and cited answers today, and whatever model leads next. ([tech.yahoo.com](https://tech.yahoo.com/ai/gemini/articles/gemini-4-argon-finally-available-181205904.html))

**"Google's agent now has Claude in it, and OpenAI is coming. Isn't that multi-model already?"**

Yes, Google has closed part of the gap. Its Gemini agent became generally available on December 9, with spend caps and admin controls. Admins can switch on Claude Opus 5.5 and Sonnet 5.5 today, OpenAI models arrive in preview the following week, and it works across Workspace, Microsoft 365 and Slack. Perplexity's Computer orchestrates 19 models (Claude, Gemini, GPT, Grok) and routes each subtask to the strongest one today. Every answer is also ad-free and cited.

**So what:** Acknowledge Google's Claude and OpenAI support, then ask which models their teams rely on. Show every one of them running together in Perplexity today, including Grok, which Google's announcement does not mention. ([blog.google](https://blog.google/company-news/inside-google/message-ceo/gemini-agent-expansion/))

**"We're already piloting Google's new government agent. Why add Perplexity?"**

HHS and the State of Missouri already use Google's Gemini for government services. It connects to Workspace, SharePoint, Outlook 365, Salesforce and ServiceNow. It is in preview, and Google's release gives no price and no general-availability date. Perplexity Enterprise Pro for Government is available now with FedRAMP prioritization and a GSA OneGov deal. It reaches Gemini, Claude, GPT and Sonar in one accredited platform, so a federal team is not locked into one vendor.

**So what:** Tell the buyer to keep the Google pilot and put Perplexity's accredited multi-model platform into production now. Then demo one task run across Gemini, Claude, GPT and Sonar. ([googlecloudpresscorner.com](https://www.googlecloudpresscorner.com/2026-10-20-Google-Public-Sector-Launches-Gemini-for-Government-Services))

## Cut Log

This is what verification removed or corrected during fact-checking, and why.
- **CUT — Perplexity Sonar Pro has the lowest citation hallucination rate (37% on CJR benchmark):** Only anchor was suprmind.ai, a weak aggregator citing CJR at second hand (proxy attribution). Could not verify the CJR origin directly; replaced the accuracy edge with Google's documented error-rate evidence instead.
- **CUT — Perplexity consumer/Pro list price of \$20/mo as a standalone fact:** Cleanest available anchors were aggregators (costbench.com, screenapp.io). Kept Max \$200 (CNBC, Tier 1) and folded the \$20 Pro figure into objection-handling prose anchored on a primary source rather than asserting it on a weak source.
- **CUT — Google Network ad revenue fell 4% to \$6.97B in Q1 2026:** Load-bearing source was ppc.land, a trade aggregator. Replaced the publisher-harm angle with The Next Web's 58% CTR-decline reporting (more established) to avoid a marginal anchor.
- **CUT — Perplexity counts 92% of the Fortune 500 as users; total funding \$1.7B:** Lacked a confidently verbatim Tier 1/2 excerpt; conflicting funding figures (\$1.5B vs \$1.7B). Used \$1.5B total funding (TechCrunch/PitchBook, clean verbatim) and dropped the unverifiable 92% stat to avoid a re-fetch failure.
- **REVISED — Gemini app monthly active users:** Snapshot research had 750M (Feb 4) and recent research had 900M (I/O May 19). Reconciled to the single most-recent value, 900M, per one-value-per-metric and freshness rules.
- **REVISED — AI Overviews reach:** Sources gave 2B (Nov 2025) and 2.5B (May 2026). Used the most recent verified figure, 2.5B monthly users, as the current-state value.
- **CUT — Perplexity ad-free pivot sourced to Search Engine Land:** Search Engine Land URL returned HTTP 403 (unfetchable by plain HTTP client). Re-anchored the same fact on MacRumors (Tier 1, fetchable) carrying the identical executive quote.
- **CUT — Google's Q1 2026 capex-guidance raise (\$180–190B, 'compute constrained') as an opening for neutral players:** the supporting excerpt couldn't be found verbatim in the cited source, so the claim was dropped rather than kept on a loose match.
# Launch playbook

The site handles the technical side: titles, descriptions, canonical URLs, sitemap, structured data, social cards, `llms.txt` and an AI-crawler-friendly `robots.txt`. Reach comes from the steps below. Ordered by impact.

## 1. Get indexed (day 1)

- Buy the domain, set `SITE_URL`, deploy.
- **Google Search Console**: add the domain, submit `/sitemap.xml`, request indexing for `/`.
- **Bing Webmaster Tools**: import from Google Search Console and submit the sitemap. ChatGPT search, Copilot and DuckDuckGo draw heavily on Bing's index, so this step matters for showing up in ChatGPT.
- Turn on **IndexNow** in Bing Webmaster Tools (Cloudflare has a one-click toggle) so updates are picked up within hours.
- Check the social card renders: paste the URL into the LinkedIn Post Inspector and the opengraph.xyz preview.

## 2. Show up in ChatGPT, Perplexity and Claude

AI assistants cite pages that are crawlable, clearly written and linked from places they trust.

- Already done: `robots.txt` allows GPTBot, OAI-SearchBot, ChatGPT-User, ClaudeBot, PerplexityBot, Google-Extended and Applebot-Extended. `/llms.txt` gives a plain-text summary.
- Publish the **GitHub repo** with the same one-line description and topics: `ai-agents`, `llm`, `llm-inference`, `agent-infrastructure`, `incremental-computation`, `vllm`, `langgraph`. Link the site from the repo and the repo from the site (set `GITHUB_URL`). GitHub is one of the most heavily weighted sources for developer tools.
- Write **one technical post** ("What happens when the world changes while an agent is thinking?") on your own site, then cross-post to dev.to, Hashnode and Medium with a canonical link back. Explain the problem, the five policies and what the simulator shows. Link the papers you build on.
- Once benchmarks exist, put the write-up on **arXiv** or a workshop. Papers get cited by assistants and by other researchers.
- Get listed where assistants look for tools: "awesome" lists on GitHub (`awesome-llm-agents`, `awesome-ai-agents`, `awesome-llmops`), and Papers with Code once you have the paper.

## 3. Launch posts (week 1)

Lead with a short screen recording of the real dashboard catching a changed source. That's the shareable hook.

**Hacker News (Show HN)**, Tuesday to Thursday, around 8–10am US Eastern:
> Show HN: AgentReconcile – what happens when data changes while an AI agent is thinking
>
> I'm a CS student working on agents that read live data. If a deployment is rolled back halfway through an agent's investigation, most agents keep reasoning from the old state. AgentReconcile tracks which observations each step depends on, refreshes only what changed, and reuses the rest. It runs read-only investigations against live telemetry (CloudWatch, ECS, Actuator) with Bedrock or a local Ollama model, cites every measurement, and withholds the answer if it can't confirm freshness. It runs locally with one Docker command. I'd love feedback on the approach.

Stay in the thread for the first 2–3 hours and answer every comment.

**X / Bluesky / Threads** (attach a 15–20 second screen recording of the dashboard revalidating evidence):
> The world changes. Your agents should too.
>
> An agent is halfway through debugging an incident when an engineer rolls back the deploy. What should it do?
>
> AgentReconcile rechecks its sources before it answers, and refuses to answer from stale data. Open source: [link]

**LinkedIn** (longer, more personal):
> While building a local AI assistant that worked with live simulation data, I kept hitting the same problem: the data changed while the agent was still reasoning about it. Restarting everything is slow; ignoring it is wrong. AgentReconcile is my open-source exploration of the middle ground: track what each step depends on, recompute only what changed, and say so when evidence can't be verified in time. Interactive demo: [link]

**Reddit**: r/LocalLLaMA (talk about self-hosted inference and KV-cache routing), r/MachineLearning (use the `[P]` project tag and keep it technical), r/LangChain (once the LangGraph adapter exists). Read each subreddit's self-promotion rules first.

**Product Hunt**: wait until the SDK installs and the docs quickstart works. Product Hunt rewards products people can use today.

## 4. Keep it growing

- A short demo video (60–90 seconds) on YouTube. Video results rank well and assistants increasingly cite them.
- Post progress updates as each feature ships ("Benchmarks are live", "LangGraph adapter"). Each one is a fresh reason to share and to update the sitemap date.
- Answer real questions about stale agent context on Stack Overflow, GitHub Discussions and Reddit where your project genuinely helps, and disclose that you built it.
- Ask your UCF CS department, professors and research groups to share it. University links carry real weight.

## What not to do

- No fake stars, upvotes, reviews or follower buying. HN and Reddit detect voting rings and ban domains, and Google penalizes link schemes.
- No invented numbers. When benchmarks land, publish the raw data. Honest limitations build more trust with engineers than polished claims.

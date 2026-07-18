Product Specification: Swarm Brainstorming Skill

Codename: The Court Jester Protocol

1. Executive Summary

The Swarm Brainstorming Skill is an agentic AI architecture designed to brute-force creative ideation and problem-solving. It is built on the premise that sometimes the best ideas come from the "idiot in the boardroom"—a perspective completely unburdened by institutional bias, filters, or conventional wisdom.

By leveraging the declining cost of AI inference, the system spawns hundreds to thousands of low-cost, low-context sub-agents (e.g., Claude 3.5 Haiku) to generate a massive volume of ideas. To overcome the natural tendency of LLMs to cluster around safe, highly-aligned answers (due to RLHF), the skill injects extreme personas and negative constraints. The resulting chaos is filtered through a two-pass discriminator system—using mathematical vector clustering to strip out duplicate noise, and a heavy-weight model to synthesize the statistically isolated outliers into emergent, non-obvious genius.

1. System Architecture Flow

[text]
[ User Prompt / Problem Statement ]
       │
       ▼
[ Stage 1: Evaluator & Seed Harness ]
       │ Generates unique personas, constraints, and negative prompts.
       ▼
[ Stage 2: The Orchestrator ]
       │ Asynchronously spins up N sub-agents with rate-limit queues.
       ▼
[ Stage 3: The Swarm ]
       │ Parallel generation of 100-1000 unfiltered, raw ideas.
       ▼
[ Stage 4: Pass 1 Discriminator (Python/Vector) ]
       │ Embeds outputs, clusters duplicates, extracts outliers.
       ▼
[ Stage 5: Pass 2 Discriminator (Heavy Agent) ]
       │ Evaluates anomalies, discards impossibilities, synthesizes gold.
       ▼
[ Final Output: Curated Insights & Baseline Heuristics ]

1. Detailed Component & Feature List

Stage 1: The Evaluator Harness (Seed Generator)

Objective: Prevent output homogeneity by forcing sub-agents out of default alignment guardrails.

• Feature: Dynamic Persona Generation: Automatically invents hundreds of distinct, radical perspectives (e.g., "19th-century industrialist," "alien supply chain analyst," "five-year-old with cardboard").

• Feature: Constraint & Negative Prompting Injection: Programmatically applies rigid constraints to sub-prompts (e.g., specific word limits, banned industry buzzwords, forced material or budget constraints).

• Feature: Variance Testing Loop: A built-in harness that runs small batches of sub-prompts, measures output similarity, and auto-tunes the constraints if the outputs are too similar before launching the full swarm.

Stage 2: The Orchestrator (Workforce Manager)

Objective: Manage massive concurrent API requests seamlessly.

• Feature: Dynamic Workforce Management: Uses asynchronous Python (asyncio) to spin up and manage hundreds of simultaneous worker agents.

• Feature: Rate Limit & Queue Handler: Actively monitors Tokens Per Minute (TPM) and Requests Per Minute (RPM). Implements dynamic throttling, queue management, and exponential backoff for 429 (Too Many Requests) errors.

• Feature: Cost Capping: Hard limits on maximum tokens or API spend per run to prevent runaway processing loops.

Stage 3: The Swarm (Generation Layer)

Objective: Rapid, high-volume, low-context idea generation.

• Feature: Micro-Context Windows: Sub-agents only receive their specific persona, their constraints, and a highly targeted slice of the problem. They do not get the full backstory, minimizing token costs and preventing over-analysis.

• Feature: Strict Output Enforcement: Forces models to output exactly one or two sentences per request. This prevents token bloat and ensures downstream mathematical processing is clean.

• Target Engine: Claude 3.5 Haiku (optimized for speed, cost, and high concurrency).

Stage 4: Pass 1 Discriminator (The Python/Vector Filter)

Objective: Algorithmically filter out the noise and identify anomalies without paying premium LLM token costs to read thousands of duplicate ideas.

• Feature: Lightweight Embeddings: Passes all swarm text through a fast, cheap embedding model to convert the textual ideas into high-dimensional mathematical vectors.

• Feature: Spatial Clustering: Uses vector similarity algorithms (e.g., K-Means or DBSCAN via scikit-learn or FAISS) to map and group semantically identical ideas.

• Feature: Noise Discard & Baseline Heuristics: Identifies dense clusters of identical ideas (e.g., "400 agents suggested building an app"). It records this count as a baseline heuristic but discards the duplicate text to save context window space.

• Feature: Outlier Extraction: Identifies the sparse, isolated data points in the vector space—the ideas that share zero similarity with the consensus. These "weird" ideas are passed forward.

Stage 5: Pass 2 Discriminator (The Synthesizer)

Objective: Refine the raw, unfiltered anomalies into highly viable, novel strategies.

• Feature: Premium Evaluation: Passes the top 20-50 isolated outliers to a high-reasoning, heavy-weight model (e.g., Claude 3.5 Sonnet).

• Feature: Feasibility Filtering: Instructs the synthesis agent to apply real-world logic, discarding outliers that are fundamentally impossible, pure hallucinations, or break the laws of physics.

• Feature: Insight Synthesis: Merges raw, weird concepts into polished, actionable strategies.

• Feature: The Final Artifact: Formats the final output, providing the baseline heuristic (what conventional wisdom dictates) contrasted against the synthesized emergent ideas (the hidden gems).

1. Edge Cases & Mitigation Strategies

• Edge Case: The Vector "Blob" (Overlapping Clusters). * Risk: The swarm still produces too similar ideas, resulting in one giant cluster and zero outliers.

 • Mitigation: If Pass 1 finds no outliers, the Orchestrator alerts the Evaluator Harness that the negative constraints failed. It triggers an auto-retry with double the constraints and higher temperatures.

• Edge Case: Cascading Rate Limit Failures during Peak Hours. * Risk: Spawning 1,000 agents triggers aggressive API throttling, causing the whole script to crash.

 • Mitigation: The Orchestrator must dynamically read response headers (like retry-after) and pause the entire async pool, prioritizing completed threads over new spawns.

• Edge Case: Meaningless Outliers. * Risk: An outlier is isolated simply because it is incoherent gibberish generated by a conflicting prompt.

 • Mitigation: Pass 2 Discriminator is explicitly prompted to act as a harsh critic, identifying and discarding "hallucinated word salad" before synthesis.

• Edge Case: Discriminator Context Bottleneck. * Risk: Too many outliers are passed to the Pass 2 model, causing it to lose the thread or bias toward frequency.

 • Mitigation: The Python filter strictly limits the payload to Pass 2 to a maximum string length or a hard cap of the top ‭$N$‬ most statistically distant vectors.

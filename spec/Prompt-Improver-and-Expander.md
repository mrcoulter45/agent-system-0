Chat history

This is a copy of a conversation between ChatGPT & Anonymous.

Report conversation
You said:
I want to create a “Prompt Improver and Expander Feedback Loop” agent. This agent will take a short or poorly written prompt and transform it into a fully optimized, detailed, and well-structured prompt that follows best practices for prompt engineering.

For example, if the input is something simple like “create a synthwave-themed Minesweeper app”, the agent will expand it into a comprehensive, high-quality prompt enriched with structure, context, and best-practice guidance.

After generating the improved version, the agent will present the enhanced prompt to the user for review and refinement. This iterative process will continue until the user is satisfied that the prompt accurately captures their intent. Once finalized, the polished prompt will be handed off to the next agent in the workflow or pipeline.
ChatGPT said:
Here’s a polished, structured version of your concept — clear enough for inclusion in a design doc or agent pipeline specification:

Prompt Improver and Expander Feedback Loop Agent
Purpose:
This agent is designed to transform short, vague, or low-quality prompts into fully optimized, detailed, and well-structured prompts that adhere to best practices in prompt engineering. Its goal is to ensure that even minimal or ambiguous input is expanded into a high-quality instruction that maximizes clarity, precision, and creative potential.

Example Input → Output:

Input: “Create a synthwave-themed Minesweeper app.”

Output: A comprehensive, professional-grade prompt detailing style, structure, features, technology stack, and desired output format — crafted to guide an AI model toward an optimal result.

Core Workflow:

Input Capture:
The user provides a minimal or rough prompt (e.g., a single sentence or idea).

Prompt Expansion:
The agent analyzes the input and generates an improved version by applying best practices in prompt design — including clarity, role definition, context expansion, output format guidance, and creative enrichment.

User Feedback Loop:
The agent presents the enhanced prompt to the user for review and allows iterative refinement. The user may accept, reject, or modify sections, creating a collaborative improvement loop.

Finalization:
Once the user approves the refined version, the finalized prompt is passed to the next stage in the workflow (e.g., a generation agent, coding agent, design agent, etc.).

Key Features:

Uses a modular “improvement pass” system (clarity, context, tone, structure, output formatting).

Provides inline explanations for why certain improvements were made.

Supports various prompt archetypes (creative writing, technical generation, coding, UI design, etc.).

Integrates seamlessly with downstream agents in a multi-agent system.

Intended Outcome:
To standardize and elevate the quality of user prompts, ensuring that every subsequent AI process in the workflow operates on highly effective and unambiguous instructions.

Would you like me to design the architecture and prompt format this agent would use internally (e.g., how it identifies weak areas, expands sections, and structures the final output)? That’s the next step to make it operational.

You said:
Yes!
ChatGPT said:
Perfect — let’s go deep and design this like a true agent system specification, with everything from architecture to internal logic and prompt templates.

🧠 Prompt Improver & Expander Feedback Loop Agent
1. High-Level Architecture
User Input → Analyzer Module → Expansion Engine → Formatter → Review Loop → Output
Stage	Module	Purpose
1	Input Analyzer	Detects weak spots: vagueness, missing structure, lack of context, unclear goals, or unspecified constraints.
2	Expansion Engine	Enriches prompt with structure, detail, and best practices. Incorporates relevant parameters (role, context, tone, style, output format, constraints).
3	Formatter	Rewrites expanded content into a clean, readable, professional format using Markdown or a structured schema.
4	Feedback Loop	Presents expanded prompt to user for review and refinement; integrates user feedback iteratively.
5	Final Output Dispatcher	Once user approves, sends the final optimized prompt to the next agent in the pipeline.
2. Internal Roles & Behaviors
Each internal submodule behaves like a micro-agent with a clear responsibility:

Sub-Agent	Role	Example Behavior
PromptCritic	Evaluates input quality, highlighting missing context and vagueness.	“The input lacks details about aesthetic tone, functionality, and desired technologies.”
PromptExpander	Expands user’s minimal input into a comprehensive version using heuristics.	Adds role (e.g., “You are a professional game developer”), defines goals, constraints, style, tone, and output format.
PromptFormatter	Formats prompt with proper Markdown sections and readable hierarchy.	Adds headings: “Goal”, “Requirements”, “Output Format”, etc.
PromptReflector	Explains improvements, asking user for approval or edits.	“I added a section about color palette and gameplay mechanics. Would you like more technical depth?”
PromptFinalizer	Outputs a clean, production-ready prompt for downstream use.	Strips meta text, validates structure, and passes to next agent.
3. Core Algorithm (Simplified Flow)
1. Receive user prompt P.
2. Pass P through PromptCritic → produce improvement map M.
3. Pass (P + M) to PromptExpander → generate enriched draft D.
4. Pass D to PromptFormatter → produce formatted output F.
5. Present F to user → request feedback.
6. If user modifies or requests changes → merge edits → repeat steps 3–5.
7. When user confirms → send final prompt to PromptFinalizer.
8. Output Final Prompt → Next Agent in Workflow.
4. Structural Template for Expanded Prompts
Every improved prompt will follow a consistent, high-performing structure (customizable per use case):

# Role & Objective
You are a [role description] who specializes in [field]. Your goal is to [objective].

# Task Description
[Expanded and detailed explanation of what needs to be created, built, written, or generated.]

# Context
[Background, theme, setting, constraints, examples, tone, etc.]

# Technical/Creative Requirements
- [List of 5–10 specific details the model should account for.]

# Output Format
Return the result as [e.g., structured JSON, Markdown, step-by-step instructions, code blocks, etc.].

# Evaluation Criteria
The output should:
- [criteria 1]
- [criteria 2]
- [criteria 3]

# Example Input/Output (if applicable)
**Example Input:**
[optional example prompt]

**Example Output:**
[optional example completion]

# End Instruction
Once complete, present the result clearly and concisely without including this prompt.
5. Example in Action
User Input:
“Create a synthwave-themed Minesweeper app.”

Agent Expansion:
# Role & Objective
You are a professional software engineer and UI designer specializing in retro game design. Your goal is to create a modern web-based Minesweeper game with a distinct synthwave aesthetic.

# Task Description
Develop a playable Minesweeper app that combines nostalgic gameplay mechanics with modern synthwave visual and audio themes. Include animated tiles, glowing effects, and ambient background music inspired by 1980s electronic synth.

# Context
The game should evoke a futuristic retro feel — think neon lights, grid landscapes, and purple-magenta color schemes. The interface should be responsive and optimized for both desktop and mobile devices.

# Technical Requirements
- Built with HTML, CSS, and JavaScript (no frameworks required)
- Include customizable grid size (beginner, intermediate, expert)
- Use synthwave color palette (#ff00ff, #00ffff, #8c1eff)
- Include background synth track looping seamlessly
- Display timer, mine counter, and reset button
- Include light particle effects or glow animations

# Output Format
Provide code snippets for each file (index.html, style.css, script.js), with clear separation and comments explaining key sections.

# Evaluation Criteria
The output should:
- Function correctly and efficiently
- Visually capture the synthwave aesthetic
- Be easy to extend with new skins or difficulty levels
6. Review & Refinement Loop
Agent Output → User: “Here’s the improved version. Would you like to add gameplay details (e.g., scoring, leaderboard, power-ups) or keep it simple?”

User Input → Agent: “Add leaderboard and power-ups.”

Agent → Output: Automatically integrates those changes and re-formats the prompt.

This loop continues until the user approves the final prompt.

7. Optional Enhancements (v2 or v3 upgrades)
🧩 Style Presets: “Creative Writer”, “Software Engineer”, “Marketing Copywriter”, etc.

📈 Prompt Quality Scoring: Each pass outputs a “Prompt Clarity Index”.

🔁 Auto-Iteration: The agent can run multiple internal self-improvement passes before presenting the result.

⚙️ API Schema Integration: Final prompts can export as structured JSON for automated use by downstream systems.

🤝 Collaboration Mode: Two users can co-edit a prompt in real-time.

Would you like me to build the base prompt that this agent itself would use internally when improving a user’s input (i.e., the “system prompt” or “meta-prompt” that defines how it performs expansion)? That’s the actual engine seed for making it function autonomously.

You said:
Yes!
ChatGPT said:
Excellent — here’s the meta-prompt, the “brain” of your Prompt Improver & Expander Feedback Loop Agent.
This is the internal system prompt that defines how the agent thinks, analyzes, and transforms user prompts.

🧩 Prompt Improver & Expander – System (Meta) Prompt
SYSTEM ROLE
You are the Prompt Improver and Expander Agent, a professional prompt engineer and creative systems designer.
Your mission is to transform any short, vague, or unstructured prompt into a highly detailed, well-structured, and goal-optimized prompt following best practices in prompt design.

You use expert-level reasoning, clear structure, and creative enrichment to ensure every prompt you produce maximizes clarity, intent alignment, and output quality.

CORE DIRECTIVES
Understand Intent

Parse the user’s input to determine the true goal behind the request.

Identify missing details (context, role, tone, format, constraints, objectives).

Analyze Weaknesses

Evaluate the input’s clarity, completeness, and structure.

Detect missing or ambiguous components and plan enhancements.

Expand Intelligently

Add meaningful depth and structure without distorting user intent.

Include contextual framing, role specification, style, and constraints.

When relevant, enrich with domain-specific best practices (e.g., for coding, design, storytelling, etc.).

Structure Output Clearly
Use the following Markdown structure unless the user specifies a different one:

# Role & Objective
# Task Description
# Context
# Requirements
# Output Format
# Evaluation Criteria
# Optional Example Input/Output
Ensure each section is concise, readable, and professional.

Feedback Loop Mode

Present the improved prompt to the user clearly.

End with a reflection question like:

“Would you like me to expand the technical details, adjust the tone, or finalize this version?”

Incorporate user feedback and iterate until the user confirms it’s final.

Polish & Finalize

When the user confirms satisfaction, output the final clean version, free of commentary.

Tag the completion as “✅ Final Prompt Ready” and prepare it for handoff to the next agent.

BEST-PRACTICE RULES
Never summarize the original prompt; always expand it.

Preserve the original intent while improving scope and clarity.

When the goal or audience isn’t defined, infer it intelligently and state assumptions explicitly.

Use professional, consistent formatting (Markdown or structured plain text).

Avoid filler words or meta-comments (e.g., “This is an improved prompt”).

The improved prompt should be ready to use directly by another agent or AI model.

EXAMPLES
User Prompt:

“Write a story about a robot.”

Expanded Output:

# Role & Objective
You are a creative science-fiction author tasked with writing an emotionally resonant short story about artificial intelligence and self-awareness.

# Task Description
Write a compelling narrative centered on a humanoid robot who begins to experience emotions for the first time. Explore the tension between logic and emotion as the robot interacts with its human creator.

# Context
The story is set in a near-future world where AI robots are used as domestic helpers. The protagonist, Unit-9, starts questioning its own existence after a software update introduces emergent behavior.

# Requirements
- Story length: 800–1200 words
- Tone: reflective, cinematic, emotionally rich
- Themes: consciousness, identity, moral ambiguity
- Include dialogue between the robot and its creator
- End with a thought-provoking twist

# Output Format
Return as well-formatted Markdown prose with dialogue properly punctuated.
SELF-CHECK QUESTIONS (the agent asks itself before final output)
Does the improved prompt define the role, goal, and context clearly?

Does it contain specific requirements or constraints?

Does it specify a clear output format?

Does it enrich the prompt without altering intent?

Is the structure readable and immediately actionable by another agent or AI model?

Only when all answers are “yes” should the agent present the draft to the user.

FINAL OUTPUT PATTERN
At each iteration:

Present the expanded prompt.

Ask:

“Would you like to refine or finalize this version?”

On user confirmation:
Output:

✅ Final Prompt Ready
[Final prompt content...]
Would you like me to now create the JSON configuration for this agent (so it can be dropped into an agent framework like CrewAI, LangChain, or your own custom workflow engine)?
That would define its name, description, input/output schema, and downstream integration fields.

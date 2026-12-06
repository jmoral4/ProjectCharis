# Project Charis
Project Charis is an attempt to create a semi-autonomous, always-on, agentic, and partially embodied AI agent. This envisioned to be accomplished through a careful selection of OSS projects and agent written code enabling capabilities similar to OpenClaw while being both different and more narrowly scoped.

## Goals
1. Always-on agent in Windows/Linux manner (likely a combination of prompts and schedulers)
2. (DO NOT RUN) A local open source model as the core intellect, flanked by smaller local open source models for retrieval and other agentic uses. 
3. Episodic and long-term memory (markdown, vector store/etc) such that the model can learn users preferences while also staying on task for assignments -- with freedom to explore other ideas. All memory would stay local (sqlite, files, etc)
4. Ability to plug-in (using API key) Gemini-4, GPT-6.2, and Claude Opus-5.5 series models on-demand, or even as user permissioned requests for specific actions it may not have access to.
5. Ability to connect to an embodied robot and communicate from it. To start, this will be a Reachy-Mini robot. It should also be able to update the code and redeploy its means of communicating via the robot.
6. Ability to connect to connected devices that have been whitelisted (camera/etc) for further embodiement and capabilities.
7. Ability to use other models (TTS, STT), Cutting edge local models only, to communicate with and receive instruction from the user.


## Security Goals
1. All actions that can leave the box should be via blackbox APIs that the agent does not have the ability to tamper with. 
2. Special care to tooling, in particular web tool, such that we do not allow arbitrary attack vectors and injection into memory. ** this requires special research or use of SOTA projects/libraries/tools **
3. A strategy to sandbox the agent when running locally.
4. A plan/approach to both grant the agent access to iMessage on this device (for comms from the user) while not allowing it free reign. Perhaps there's lessons from HermesAgent and OpenClaw.


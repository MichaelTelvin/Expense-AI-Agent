---
name: stride-threat-model
description: >-
  Performs a systematic STRIDE threat modeling assessment on the current
  project's codebase and architecture. Use for requested security audits or
  implementation phases that change trust boundaries.
---

# STRIDE Threat Modeling Skill

## Goal

Guide the agent to analyze the workspace directory structure, configuration
files, and code files to produce a structured `threat_model.md` assessment.

## Instructions

1. **Analyze System Boundaries**: Map the entry points (tools, workflows,
   prompts) and data storage layers.

2. **STRIDE Evaluation**: Evaluate the system against the six STRIDE pillars:
   - **Spoofing**: Are caller identity boundaries verified before executing
     sensitive tool logic?
   - **Tampering**: Can users manipulate data flows, parameters, or underlying
     state?
   - **Repudiation**: Are critical transactions securely logged?
   - **Information Disclosure**: Are we risking leakage of PII, internal tokens,
     or raw stack traces?
   - **Denial of Service**: Are there rate limits on expensive database or LLM
     queries?
   - **Elevation of Privilege**: Can an unauthenticated user bypass access
     control to reach privileged tool actions?

3. **Output**: Generate a highly structured `threat_model.md` saved directly
   into the workspace root.

## Expense service boundaries

Trace Pub/Sub ingress, durable inbox claims, canonical expense records, ADK
session events, advisory model calls, human interrupts, authenticated manager
context, the decision tool and immutable audit transaction. Include optional
trusted ADK/A2A interfaces, development hooks and model-provider endpoints.

For each finding, identify its enforcement point, an abuse case, supporting test
or source evidence, severity, and residual deployment assumptions. Distinguish
controls actually implemented from recommendations. Never describe heuristic
PII/injection detection as comprehensive, bearer tokens as SSO, or inbox/ledger/
session transactions as atomic together. Failed deliveries need reconciliation.
Provider selection must not expose authority, credentials or endpoints to input.

Do not run live attacks against production services or include credentials/raw
personal data in the report. Update the assessment date and verification evidence
only when those checks were actually performed. See ../../CONTEXT.md for the
planning gate and ../../../threat_model.md for the maintained assessment.

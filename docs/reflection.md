# Implementation reflection

LeadPilot separates durable intake, bounded extraction, deterministic scoring and side effects. The model provides structured facts with evidence. The database owns consent, identity, decision versions and job leases. This design makes replay and handover easier to explain, while requiring more transaction and recovery logic.

The corrected synthetic benchmark matched 30/30 lead labels with 11/11 Hot recall per offline variant, and the independent scenario checker passed all 16 cases. These are small, authored cases. They do not establish real-model accuracy. The original development run missed a planned purchase because the recognizer could not extract its need; the corrected rerun preserved the original results and labels.

The local 50-request batch took 2.82 seconds serially and 2.28 seconds with five workers. The concurrent p95 increased, and the serial run included profiling overhead. Provider latency and billed model cost are unknown because live calls were not made.

Priorities for future work are an authorized, independently reviewed model benchmark, calibrated confidence, a verified live test channel, stronger identity verification, and monitoring of unresolved effects and handover response time. AI coding assistance was used to design, implement, test and document the project. The candidate still needs to verify the claims, reproduce the demo and rehearse the decisions independently.

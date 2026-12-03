# Scenario Run Report
Generated: 2026-11-28T06:26:04.184469Z

## Summary

| Scenario | Incidents | Resolved | Escalated | Skipped |
|---|---|---|---|---|
| flaky_test | 5 | 3 | 2 | 0 |
| code_defect | 5 | 3 | 2 | 0 |
| bad_deployment | 5 | 3 | 2 | 0 |
| repeat_run | 5 | 1 | 2 | 2 |

## Incident Detail

### flaky_test

**Argo CD app 'traffic-api' is Degraded** (`INC-5ba5d9ad3999`)
- System: argocd
- Status: resolved
- Root cause: A recent deployment introduced a regression that causes the service to return HTTP 500s and exceeds the error rate threshold.
- Proposed action: argocd_rollback
- Policy allowed: True

**Workflow 'CI' failed on feature/probe-filter branch** (`INC-03b2b2457f06`)
- System: github_actions
- Status: resolved
- Root cause: A code change to src/traffic_api/router.py introduced a logic defect that caused a unit test to fail.
- Proposed action: escalate_to_commit_author
- Policy allowed: True

**Workflow 'CI' failed on docs/update-readme branch** (`INC-493a33c90ca8`)
- System: github_actions
- Status: resolved
- Root cause: A timing-sensitive test failed on a documentation-only commit (flaky test).
- Proposed action: github_rerun_failed_jobs
- Policy allowed: True

**Jenkins job 'smoke-check' build #42 FAILURE** (`INC-28288629dca9`)
- System: jenkins
- Status: escalated
- Root cause: This failure is downstream of the bad deployment (traffic-api). Fix the root cause first.
- Proposed action: None
- Policy allowed: None
- Escalation: https://github.com/example/traffic-api/issues/mock-1795847163

**Airflow task 'fetch_probe_data' in run 'scheduled__2026-11-28' failed** (`INC-6d74255a79d1`)
- System: airflow
- Status: escalated
- Root cause: This failure is downstream of the bad deployment (traffic-api). Fix the root cause first.
- Proposed action: None
- Policy allowed: None
- Escalation: https://github.com/example/traffic-api/issues/mock-1795847163

### code_defect

**Argo CD app 'traffic-api' is Degraded** (`INC-5ba5d9ad3999`)
- System: argocd
- Status: resolved
- Root cause: A recent deployment introduced a regression that causes the service to return HTTP 500s and exceeds the error rate threshold.
- Proposed action: argocd_rollback
- Policy allowed: True

**Workflow 'CI' failed on feature/probe-filter branch** (`INC-03b2b2457f06`)
- System: github_actions
- Status: resolved
- Root cause: A code change to src/traffic_api/router.py introduced a logic defect that caused a unit test to fail.
- Proposed action: escalate_to_commit_author
- Policy allowed: True

**Workflow 'CI' failed on docs/update-readme branch** (`INC-493a33c90ca8`)
- System: github_actions
- Status: resolved
- Root cause: A timing-sensitive test failed on a documentation-only commit (flaky test).
- Proposed action: github_rerun_failed_jobs
- Policy allowed: True

**Jenkins job 'smoke-check' build #42 FAILURE** (`INC-28288629dca9`)
- System: jenkins
- Status: escalated
- Root cause: This failure is downstream of the bad deployment (traffic-api). Fix the root cause first.
- Proposed action: None
- Policy allowed: None
- Escalation: https://github.com/example/traffic-api/issues/mock-1795847163

**Airflow task 'fetch_probe_data' in run 'scheduled__2026-11-28' failed** (`INC-6d74255a79d1`)
- System: airflow
- Status: escalated
- Root cause: This failure is downstream of the bad deployment (traffic-api). Fix the root cause first.
- Proposed action: None
- Policy allowed: None
- Escalation: https://github.com/example/traffic-api/issues/mock-1795847163

### bad_deployment

**Argo CD app 'traffic-api' is Degraded** (`INC-5ba5d9ad3999`)
- System: argocd
- Status: resolved
- Root cause: A recent deployment introduced a regression that causes the service to return HTTP 500s and exceeds the error rate threshold.
- Proposed action: argocd_rollback
- Policy allowed: True

**Workflow 'CI' failed on feature/probe-filter branch** (`INC-03b2b2457f06`)
- System: github_actions
- Status: resolved
- Root cause: A code change to src/traffic_api/router.py introduced a logic defect that caused a unit test to fail.
- Proposed action: escalate_to_commit_author
- Policy allowed: True

**Workflow 'CI' failed on docs/update-readme branch** (`INC-493a33c90ca8`)
- System: github_actions
- Status: resolved
- Root cause: A timing-sensitive test failed on a documentation-only commit (flaky test).
- Proposed action: github_rerun_failed_jobs
- Policy allowed: True

**Jenkins job 'smoke-check' build #42 FAILURE** (`INC-28288629dca9`)
- System: jenkins
- Status: escalated
- Root cause: This failure is downstream of the bad deployment (traffic-api). Fix the root cause first.
- Proposed action: None
- Policy allowed: None
- Escalation: https://github.com/example/traffic-api/issues/mock-1795847163

**Airflow task 'fetch_probe_data' in run 'scheduled__2026-11-28' failed** (`INC-6d74255a79d1`)
- System: airflow
- Status: escalated
- Root cause: This failure is downstream of the bad deployment (traffic-api). Fix the root cause first.
- Proposed action: None
- Policy allowed: None
- Escalation: https://github.com/example/traffic-api/issues/mock-1795847164

### repeat_run

**Argo CD app 'traffic-api' is Degraded** (`INC-5ba5d9ad3999`)
- System: argocd
- Status: resolved
- Root cause: A recent deployment introduced a regression that causes the service to return HTTP 500s and exceeds the error rate threshold.
- Proposed action: argocd_rollback
- Policy allowed: True

**Workflow 'CI' failed on feature/probe-filter branch** (`INC-03b2b2457f06`)
- System: github_actions
- Status: skipped
- Root cause: N/A
- Proposed action: None
- Policy allowed: None

**Workflow 'CI' failed on docs/update-readme branch** (`INC-493a33c90ca8`)
- System: github_actions
- Status: skipped
- Root cause: N/A
- Proposed action: None
- Policy allowed: None

**Jenkins job 'smoke-check' build #42 FAILURE** (`INC-28288629dca9`)
- System: jenkins
- Status: escalated
- Root cause: This failure is downstream of the bad deployment (traffic-api). Fix the root cause first.
- Proposed action: None
- Policy allowed: None
- Escalation: https://github.com/example/traffic-api/issues/mock-1795847164

**Airflow task 'fetch_probe_data' in run 'scheduled__2026-11-28' failed** (`INC-6d74255a79d1`)
- System: airflow
- Status: escalated
- Root cause: This failure is downstream of the bad deployment (traffic-api). Fix the root cause first.
- Proposed action: None
- Policy allowed: None
- Escalation: https://github.com/example/traffic-api/issues/mock-1795847164

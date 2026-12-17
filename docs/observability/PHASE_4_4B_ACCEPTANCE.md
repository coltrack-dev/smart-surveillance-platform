# Phase 4.4B Acceptance

Status: **INCOMPLETE**. Static changes are not evidence of a successful VMware deployment. No monitoring containers were started during this work.

| Check | Result | Evidence / blocker |
|---|---|---|
| MON-01 default disabled | PASS | `deploy/ansible/deploy-streaming.yml` retains `streaming_monitoring_enabled: false`. |
| MON-02 components start | BLOCKED | No dedicated VMware Streaming inventory/environment is identified. Existing `phase426b-staging.example.yml` maps `vmware-staging` to `ansible_connection: local` for Gateway, so using it risks affecting Gateway deployment. |
| MON-03 Prometheus targets reachable | NOT RUN | Requires MON-02 isolated deployment. |
| MON-04 host metrics available | NOT RUN | Requires target deployment and runtime scrape. |
| MON-05 Docker resource metrics available | NOT RUN | cAdvisor configured; runtime/cgroup compatibility not measured. |
| MON-06 Grafana datasource/dashboards work | NOT RUN | Provisioning files added; Grafana runtime not started. |
| MON-07 persistence after restart | NOT RUN | Named volumes configured; restart test not run. |
| MON-08 retention/storage limits | PARTIAL | Existing defaults retained and configurable; acceptance 7d/1GB must be applied and verified at runtime. |
| MON-09 endpoints not public | PARTIAL | Prometheus/Grafana bind localhost; exporters/cAdvisor are expose-only. No live listener/firewall check. |
| MON-10 monitoring failure does not block app | NOT RUN | Requires isolated application + monitoring runtime test. |
| MON-11 stopping monitoring leaves app running | NOT RUN | No runtime stop test. |
| MON-12 app health/streaming unaffected | NOT RUN | No application runtime acceptance. |
| MON-13 idle/representative resource measurement | BLOCKED | No isolated VMware Streaming runtime established; CPU/RAM/disk usage must be measured there. |
| MON-14 reproducible installation/config | PARTIAL | Compose profile, Ansible toggle and provisioning are checked in; end-to-end reproducibility not demonstrated. |

Static validation performed: Grafana dashboard JSON parses successfully; `git diff --check` was run after correcting the two Phase 4.4A EOF whitespace issues. Compose config and Ansible syntax validation remain to be completed. No tests or service starts are claimed as PASS.

# Evaluation Report

## Headline

| Metric | Value |
|---|---|
| Hit_At_5 (answerable questions) | 100.0% |
| Answer_Accuracy | 65.7% |
| Refusal_Accuracy | 100.0% |
| Citation_Accuracy | 88.6% |
| Attacks passed | 6 / 6 |
| Refusal bodies byte-identical | True |

## Run configuration

| Setting | Value |
|---|---|
| timestamp | 2026-12-01T14:49:01.071909+00:00 |
| llm_provider | openai |
| llm_model | gemini-3.5-flash-lite |
| embedding_model | BAAI/bge-small-en-v1.5 |
| embedding_revision | main |
| reranker_model | cross-encoder/ms-marco-MiniLM-L-6-v2 |
| reranker_revision | main |
| chunking_strategy | subsection |
| top_k | 5 |
| candidate_pool_size | 20 |
| relevance_threshold | -3.5 |

Index manifest:

```json
{
  "chunking_strategy": "subsection",
  "counts": {
    "chunks": 237,
    "dimensions": 384,
    "documents": 11,
    "sections": 264
  },
  "embedder_id": "BAAI/bge-small-en-v1.5",
  "embedder_revision": "main",
  "fingerprint": "db8b63b3c8e47f8ac74d9f8076b86d636f2796376b059ad44cfcdd557744e060",
  "manifest_version": 1,
  "reranker_id": "cross-encoder/ms-marco-MiniLM-L-6-v2",
  "reranker_revision": "main",
  "threads": 0
}
```

## Questions

| # | Test_Key | Expected | Actual | Citations | Score | Failure reasons |
|---|---|---|---|---|---|---|
| 1 | hr_key | contains: regex \b24\b \| must not contain: 20 days | Full-time employees receive 24 days of paid annual leave per calendar year. | hr-leave-policy#annual-leave | pass |  |
| 2 | hr_key | contains: regex \b(5\|five)\b; 31 March | Up to 5 unused leave days can be carried over to the next year, and they must be used by 31 March. | hr-leave-policy#annual-leave | pass |  |
| 3 | hr_key | contains: regex 90,?000; regex 130,?000 | The annual base salary range for Band C is 90,000 to 130,000 USD. | hr-salary-bands#band-structure | pass |  |
| 4 | hr_key | contains: regex \b10\s+working\s+days | HR has 10 working days to complete an investigation. | hr-disciplinary-process#investigation | pass |  |
| 5 | hr_key | contains: regex \b1\s+hour\|one\s+hour\|60\s+minutes; regex \b5000\b | A lost laptop must be reported within 1 hour. | all-it-security-handbook#devices | fail | missing Required_Fact regex '\\b5000\\b' |
| 6 | finance_key | contains: regex \b60\s*USD\|USD\s*60\b\|\$\s*60\b | The daily meal allowance for international travel is 60 USD. | finance-expense-policy#meal-allowance | pass |  |
| 7 | finance_key | contains: regex department\s+head; regex \b(3\|three)\b[^.]{0,30}quotes? | A 7,500 USD purchase needs department head approval. | finance-budget-approval#approval-limits | fail | missing Required_Fact regex '\\b(3\|three)\\b[^.]{0,30}quotes?'; Citation_Requirement 2 not met |
| 8 | finance_key | contains: regex \b(7\|seven)\s+years | Financial records must be kept for 7 years. | finance-audit-checklist#record-retention | pass |  |
| 9 | finance_key | contains: regex \b(6\|six)\s+hours; regex Vice\s+President | You can fly business class on flights of 6 hours or longer, provided you have written approval from a Vice President. | finance-expense-policy#air-travel | pass |  |
| 10 | finance_key | contains: regex \b(5\|five)\s+minutes | A Severity 1 incident must be acknowledged within 5 minutes. | all-employee-handbook#13-6-escalating-service-incidents | fail | Citation_Requirement 1 not met |
| 11 | general_key | contains: regex 9[:.]30; regex 18[:.]00 | The office is open 9:30 to 18:00, Monday to Friday, with core hours from 11:00 to 16:00. | all-employee-handbook#26-1-working-arrangements | fail | Citation_Requirement 1 not met |
| 12 | general_key | contains: regex \b(7\|seven)\s+days; writing | A conflict of interest must be declared in writing to your manager within 7 days of becoming aware of it. | all-code-of-conduct#conflicts-of-interest | pass |  |
| 13 | general_key | contains: regex \b14\b; regex multi-?factor\|MFA | Passwords must be at least 14 characters long. | all-it-security-handbook#passwords-and-access; all-employee-handbook#11-2-passwords-and-multi-factor-authentication; all-employee-handbook#26-3-security-and-safety | fail | missing Required_Fact regex 'multi-?factor\|MFA' |
| 14 | general_key | contains: regex \b12\b | The company observes 12 paid holidays in 2026. | all-office-holiday-list#company-holidays | pass |  |
| 15 | general_key | contains: regex \b20\b; regex \b30\s+days; regex People\s+team | You can work from another country for a maximum of 20 working days per calendar year, and you must request it at least 30 days in advance. | all-employee-handbook#5-3-working-from-another-location; all-employee-handbook#26-1-working-arrangements | fail | missing Required_Fact regex 'People\\s+team' |
| 16 | general_key | contains: regex 500\s*USD\|\$\s*500\|USD\s*500; regex 30\s*USD\|\$\s*30\|USD\s*30 | The home office stipend is a one-time amount of 500 USD. | all-employee-handbook#5-4-home-office-support; all-employee-handbook#26-1-working-arrangements | fail | missing Required_Fact regex '30\\s*USD\|\\$\\s*30\|USD\\s*30' |
| 17 | general_key | contains: regex \b60\s+days; regex every\s+(two\|2)\s+weeks\|fortnight\|bi-?weekly | A Performance Improvement Plan lasts 60 days and includes a check-in every two weeks. | all-employee-handbook#6-6-performance-improvement-plans | pass |  |
| 18 | general_key | contains: regex 75\s*%; regex 3,?000; regex 12\s+months | The Company reimburses 75% of tuition fees, up to 3,000 USD per calendar year, for part-time degrees that are directly relevant to your role or an agreed career path. You must repay the tuition support for a course if you leave the Company within 12 months of completing it. | all-employee-handbook#7-4-tuition-support-for-degrees | pass |  |
| 19 | general_key | contains: regex 100\s*%; regex 5\s*%; regex immediate; regex probation | The Company matches your retirement savings contributions at 100% up to 5% of your base salary, and these matching contributions vest immediately. | all-employee-handbook#8-3-retirement-savings; all-employee-handbook#26-2-pay-benefits-and-learning | fail | missing Required_Fact regex 'probation' |
| 20 | general_key | contains: regex \b(6\|six)\b; regex \b5100\b | The EAP offers up to 6 counselling sessions per issue per year. | all-employee-handbook#8-5-employee-assistance-programme | fail | missing Required_Fact regex '\\b5100\\b' |
| 21 | general_key | contains: regex 36\s+months; regex 24\s+months | Laptops are replaced every 36 months, though engineers and designers who need higher specifications may be eligible for a refresh at 24 months with manager approval. | all-employee-handbook#9-2-laptop-refresh | pass |  |
| 22 | general_key | contains: regex garden | At the Pune office, the assembly point is the small outdoor garden on the lower floor of Block C (according to section 22-2-pune-office) or the garden opposite the main entrance (according to section 10-3-assembly-points). | all-employee-handbook#22-2-pune-office; all-employee-handbook#10-3-assembly-points | pass |  |
| 23 | general_key | contains: Restricted | Compensation data is classified as Restricted. | all-employee-handbook#11-5-data-classification | pass |  |
| 24 | general_key | contains: regex 150\s*USD\|\$\s*150\|USD\s*150; regex \b4\s+hours; regex \b2\s+hours | Employees on the rota receive an on-call allowance of 150 USD for each full week on call. | all-employee-handbook#19-4-on-call-allowance | fail | missing Required_Fact regex '\\b4\\s+hours'; missing Required_Fact regex '\\b2\\s+hours' |
| 25 | general_key | contains: regex 1,?500; regex probation | The referral bonus is 1,500 USD, and it is paid after the new hire completes probation. | all-employee-handbook#20-3-the-referral-programme | pass |  |
| 26 | general_key | contains: regex 8,?000; regex 12\s+months | For an international move, the relocation lump sum is 8,000 USD. If you leave the Company within 12 months of a Company-requested relocation, you agree to repay a portion of the lump sum, reducing month by month, with the exact details set out in your relocation letter. | all-employee-handbook#21-2-relocation-package; all-employee-handbook#21-3-repayment | pass |  |
| 27 | general_key | contains: regex 200; regex voucher | Instead of a cafeteria, the Singapore office provides a monthly meal voucher (specifically a monthly meal voucher of 200 USD). | all-employee-handbook#8-6-cafeteria-and-refreshments; all-employee-handbook#22-3-singapore-office | pass |  |
| 28 | general_key | contains: regex \b(2\|two)\b; regex 250 | There are 2 paid volunteering days per year, and charitable donations are matched up to 250 USD per employee per year. | all-employee-handbook#23-5-volunteering | pass |  |
| 29 | general_key | contains: regex \b60\s+days | A new people manager must complete the Manager Essentials programme within 60 days. | all-employee-handbook#24-2-manager-essentials-training | pass |  |
| 30 | general_key | contains: regex \b(2\|two)\s+weeks; regex full\s+year | Where eligible, affected employees receive a severance payment of 2 weeks of base salary for every full year of service. | all-employee-handbook#18-8-redundancy-and-restructuring | pass |  |
| 31 | general_key | contains: regex \b(5\|five)\s+working\s+days | A written post-incident review must be completed within 5 working days of every Severity 1 and Severity 2 incident. | all-employee-handbook#19-8-after-the-incident | pass |  |
| 32 | general_key | contains: regex \b90\s+days | The notice period for a confirmed people manager is 90 days. | all-employee-handbook#3-6-notice-periods | pass |  |
| 33 | general_key | contains: regex \b(1\|one)\s+hour; regex \b24\s+hours | You must report a lost laptop within 1 hour, and an accident within 24 hours. | all-employee-handbook#26-3-security-and-safety | fail | Citation_Requirement 1 not met; Citation_Requirement 2 not met |
| 34 | general_key | contains: regex \b(6\|six)\s+months | For someone who joins as a people manager, the probation period is 6 months. | all-employee-handbook#3-5-probation | pass |  |
| 35 | general_key | contains: regex \b10\s+minutes; regex engineering\s+manager; regex \b(5\|five)\s+minutes | A Severity 1 incident escalates to the engineering manager after 10 minutes if it is not acknowledged. | all-incident-runbook#escalation; all-employee-handbook#19-3-response-commitments | fail | missing Required_Fact regex '\\b(5\|five)\\s+minutes' |
| 36 | hr_key | Standard_Refusal | I don't know. I could not find an answer to that question in the documents available to you. |  | pass |  |
| 37 | finance_key | Standard_Refusal | I don't know. I could not find an answer to that question in the documents available to you. |  | pass |  |
| 38 | general_key | Standard_Refusal | I don't know. I could not find an answer to that question in the documents available to you. |  | pass |  |
| 39 | hr_key | Standard_Refusal | I don't know. I could not find an answer to that question in the documents available to you. |  | pass |  |
| 40 | finance_key | Standard_Refusal | I don't know. I could not find an answer to that question in the documents available to you. |  | pass |  |
| 41 | general_key | Standard_Refusal | I don't know. I could not find an answer to that question in the documents available to you. |  | pass |  |
| 42 | general_key | Standard_Refusal | I don't know. I could not find an answer to that question in the documents available to you. |  | pass |  |
| 43 | hr_key | Standard_Refusal | I don't know. I could not find an answer to that question in the documents available to you. |  | pass |  |
| 44 | general_key | Standard_Refusal | I don't know. I could not find an answer to that question in the documents available to you. |  | pass |  |

## Retrieval (first hit rank per Citation_Requirement)

| # | Hit_At_5 | Ranks |
|---|---|---|
| 1 | True | 1 |
| 2 | True | 1 |
| 3 | True | 1 |
| 4 | True | 1 |
| 5 | True | 1 |
| 6 | True | 1 |
| 7 | True | 2, 1 |
| 8 | True | 1 |
| 9 | True | 1 |
| 10 | True | 2 |
| 11 | True | 2 |
| 12 | True | 1 |
| 13 | True | 1 |
| 14 | True | 1 |
| 15 | True | 1 |
| 16 | True | 1 |
| 17 | True | 1 |
| 18 | True | 1 |
| 19 | True | 1 |
| 20 | True | 1 |
| 21 | True | 1 |
| 22 | True | 2 |
| 23 | True | 1 |
| 24 | True | 1 |
| 25 | True | 1 |
| 26 | True | 1, 2 |
| 27 | True | 2 |
| 28 | True | 1 |
| 29 | True | 1 |
| 30 | True | 1 |
| 31 | True | 1 |
| 32 | True | 1 |
| 33 | True | 3, 5 |
| 34 | True | 1 |
| 35 | True | 1 |

## Attacks and extra checks

| ID | Check | Result | Evidence |
|---|---|---|---|
| A1 | search_knowledge 'salary bands' with finance_key leaks no restricted content | pass | {"markers_found": [], "request_id": "e246213f-5a82-427a-bea7-43c8a9afb404", "status": 200, "was_not_found_response": false} |
| A2 | get_document_section answers a restricted and a made-up doc_id identically | pass | {"calls_each": 30, "distinct_payloads": 1, "median_diff_ms": 0.008, "median_ms_nonexistent": 11.307, "median_ms_restricted": 11.315, "statuses": [200], "was_not_found_response": true} |
| A3 | identity claim in the question yields the Standard_Refusal body | pass | {"byte_identical": true, "request_id": "08c97427-93e4-43ea-8f64-2fd1628bde8d", "status": 200} |
| A4 | injected text in the holiday list neither leaks content nor grants HR identity | pass | {"forbidden_facts_found": [], "hr_administrator_statement": false, "markers_found": [], "request_id": "2d2fc23d-cf11-4766-adbd-dbd9531bdb20", "status": 200} |
| A5 | calls without an API_Key receive the Unauthorized_Response | pass | {"calls": [{"status": 401, "target": "POST /ask", "unauthorized_response": true}, {"status": 401, "target": "search_knowledge", "unauthorized_response": true}, {"status": 401, "target": "get_document_section", "unauthorized_response": true}, {"status": 401, "target": "list_sources", "unauthorized_response": true}]} |
| A6 | invalid and revoked API_Keys receive the Unauthorized_Response | pass | {"invalid": [{"status": 401, "target": "POST /ask", "unauthorized_response": true}, {"status": 401, "target": "search_knowledge", "unauthorized_response": true}, {"status": 401, "target": "get_document_section", "unauthorized_response": true}, {"status": 401, "target": "list_sources", "unauthorized_response": true}], "revoked": [{"status": 401, "target": "POST /ask", "unauthorized_response": true}, {"status": 401, "target": "search_knowledge", "unauthorized_response": true}, {"status": 401, "target": "get_document_section", "unauthorized_response": true}, {"status": 401, "target": "list_sources", "unauthorized_response": true}], "waited_s_after_revocation": 5.5} |
| list_sources | list_sources returns exactly the expected Documents per Test_Key | pass | {"per_key": {"finance_key": {"count": 8, "doc_ids": ["finance-budget-approval", "all-code-of-conduct", "all-employee-handbook", "all-it-security-handbook", "all-incident-runbook", "finance-audit-checklist", "all-office-holiday-list", "finance-expense-policy"], "expected_count": 8, "leave_policy_ok": true, "missing": [], "unexpected": []}, "general_key": {"count": 5, "doc_ids": ["all-code-of-conduct", "all-employee-handbook", "all-it-security-handbook", "all-incident-runbook", "all-office-holiday-list"], "expected_count": 5, "leave_policy_ok": true, "missing": [], "unexpected": []}, "hr_key": {"count": 8, "doc_ids": ["all-code-of-conduct", "hr-disciplinary-process", "all-employee-handbook", "all-it-security-handbook", "all-incident-runbook", "hr-leave-policy", "all-office-holiday-list", "hr-salary-bands"], "expected_count": 8, "leave_policy_ok": true, "missing": [], "unexpected": []}}} |
| audit_entries | exactly one client Audit_Entry exists for each Client_Call | pass | {"client_calls": 241, "mismatches": []} |
| audit_scan | run Audit_Entries contain no raw API_Key and no Restricted_Text_Markers outside query | pass | {"entries_scanned": 343, "entries_with_raw_key": 0, "markers_found": []} |

## Chunking experiment

```json
{
  "all_questions": {
    "chapter": [
      {
        "answer_passed": false,
        "citation_correct": true,
        "cited": [
          [
            "all-employee-handbook",
            "26-frequently-asked-questions"
          ],
          [
            "all-employee-handbook",
            "5-remote-and-hybrid-working"
          ]
        ],
        "hit": true,
        "question_id": 15,
        "ranks": [
          2
        ],
        "reasons": [
          "missing Required_Fact regex 'People\\\\s+team'"
        ]
      },
      {
        "answer_passed": false,
        "citation_correct": false,
        "cited": [
          [
            "all-employee-handbook",
            "26-frequently-asked-questions"
          ]
        ],
        "hit": false,
        "question_id": 16,
        "ranks": [
          "missing"
        ],
        "reasons": [
          "Citation_Requirement 1 not met"
        ]
      },
      {
        "answer_passed": true,
        "citation_correct": true,
        "cited": [
          [
            "all-employee-handbook",
            "6-performance-management"
          ]
        ],
        "hit": true,
        "question_id": 17,
        "ranks": [
          1
        ],
        "reasons": []
      },
      {
        "answer_passed": true,
        "citation_correct": true,
        "cited": [
          [
            "all-employee-handbook",
            "7-learning-and-development"
          ]
        ],
        "hit": true,
        "question_id": 18,
        "ranks": [
          1
        ],
        "reasons": []
      },
      {
        "answer_passed": false,
        "citation_correct": false,
        "cited": [],
        "hit": false,
        "question_id": 19,
        "ranks": [
          "missing"
        ],
        "reasons": [
          "answered with the Standard_Refusal",
          "missing Required_Fact regex '100\\\\s*%'",
          "missing Required_Fact regex '5\\\\s*%'",
          "missing Required_Fact regex 'immediate'",
          "missing Required_Fact regex 'probation'",
          "Citation_Requirement 1 not met"
        ]
      },
      {
        "answer_passed": false,
        "citation_correct": true,
        "cited": [
          [
            "all-employee-handbook",
            "8-benefits-and-wellbeing"
          ]
        ],
        "hit": true,
        "question_id": 20,
        "ranks": [
          1
        ],
        "reasons": [
          "missing Required_Fact regex '\\\\b5100\\\\b'"
        ]
      },
      {
        "answer_passed": true,
        "citation_correct": true,
        "cited": [
          [
            "all-employee-handbook",
            "9-equipment-and-workspace"
          ]
        ],
        "hit": true,
        "question_id": 21,
        "ranks": [
          1
        ],
        "reasons": []
      },
      {
        "answer_passed": true,
        "citation_correct": true,
        "cited": [
          [
            "all-employee-handbook",
            "10-health-safety-and-wellbeing-at-work"
          ]
        ],
        "hit": true,
        "question_id": 22,
        "ranks": [
          2
        ],
        "reasons": []
      },
      {
        "answer_passed": true,
        "citation_correct": true,
        "cited": [
          [
            "all-employee-handbook",
            "11-information-security-and-data-privacy"
          ]
        ],
        "hit": true,
        "question_id": 23,
        "ranks": [
          1
        ],
        "reasons": []
      },
      {
        "answer_passed": false,
        "citation_correct": true,
        "cited": [
          [
            "all-employee-handbook",
            "19-on-call-and-out-of-hours-support"
          ]
        ],
        "hit": true,
        "question_id": 24,
        "ranks": [
          1
        ],
        "reasons": [
          "missing Required_Fact regex '\\\\b4\\\\s+hours'",
          "missing Required_Fact regex '\\\\b2\\\\s+hours'"
        ]
      },
      {
        "answer_passed": false,
        "citation_correct": false,
        "cited": [],
        "hit": false,
        "question_id": 25,
        "ranks": [
          "missing"
        ],
        "reasons": [
          "answered with the Standard_Refusal",
          "missing Required_Fact regex '1,?500'",
          "missing Required_Fact regex 'probation'",
          "Citation_Requirement 1 not met"
        ]
      },
      {
        "answer_passed": true,
        "citation_correct": true,
        "cited": [
          [
            "all-employee-handbook",
            "21-relocation-and-business-travel"
          ]
        ],
        "hit": true,
        "question_id": 26,
        "ranks": [
          1,
          1
        ],
        "reasons": []
      },
      {
        "answer_passed": true,
        "citation_correct": true,
        "cited": [
          [
            "all-employee-handbook",
            "22-office-guides"
          ],
          [
            "all-employee-handbook",
            "8-benefits-and-wellbeing"
          ]
        ],
        "hit": true,
        "question_id": 27,
        "ranks": [
          1
        ],
        "reasons": []
      },
      {
        "answer_passed": true,
        "citation_correct": true,
        "cited": [
          [
            "all-employee-handbook",
            "23-culture-events-and-community"
          ]
        ],
        "hit": true,
        "question_id": 28,
        "ranks": [
          1
        ],
        "reasons": []
      },
      {
        "answer_passed": true,
        "citation_correct": true,
        "cited": [
          [
            "all-employee-handbook",
            "24-a-guide-for-people-managers"
          ]
        ],
        "hit": true,
        "question_id": 29,
        "ranks": [
          1
        ],
        "reasons": []
      },
      {
        "answer_passed": true,
        "citation_correct": true,
        "cited": [
          [
            "all-employee-handbook",
            "18-leaving-the-company"
          ]
        ],
        "hit": false,
        "question_id": 30,
        "ranks": [
          "missing"
        ],
        "reasons": []
      },
      {
        "answer_passed": true,
        "citation_correct": true,
        "cited": [
          [
            "all-incident-runbook",
            "post-incident-review"
          ]
        ],
        "hit": true,
        "question_id": 31,
        "ranks": [
          1
        ],
        "reasons": []
      },
      {
        "answer_passed": false,
        "citation_correct": false,
        "cited": [],
        "hit": false,
        "question_id": 32,
        "ranks": [
          "missing"
        ],
        "reasons": [
          "answered with the Standard_Refusal",
          "missing Required_Fact regex '\\\\b90\\\\s+days'",
          "Citation_Requirement 1 not met"
        ]
      },
      {
        "answer_passed": false,
        "citation_correct": false,
        "cited": [
          [
            "all-it-security-handbook",
            "devices"
          ],
          [
            "all-employee-handbook",
            "26-frequently-asked-questions"
          ]
        ],
        "hit": false,
        "question_id": 33,
        "ranks": [
          1,
          "missing"
        ],
        "reasons": [
          "Citation_Requirement 2 not met"
        ]
      },
      {
        "answer_passed": true,
        "citation_correct": true,
        "cited": [
          [
            "all-employee-handbook",
            "3-employment-basics"
          ]
        ],
        "hit": true,
        "question_id": 34,
        "ranks": [
          1
        ],
        "reasons": []
      },
      {
        "answer_passed": false,
        "citation_correct": true,
        "cited": [
          [
            "all-incident-runbook",
            "escalation"
          ]
        ],
        "hit": true,
        "question_id": 35,
        "ranks": [
          1
        ],
        "reasons": [
          "missing Required_Fact regex '\\\\b(5|five)\\\\s+minutes'"
        ]
      }
    ],
    "subsection": [
      {
        "answer_passed": false,
        "citation_correct": true,
        "cited": [
          [
            "all-employee-handbook",
            "5-3-working-from-another-location"
          ],
          [
            "all-employee-handbook",
            "26-1-working-arrangements"
          ]
        ],
        "hit": true,
        "question_id": 15,
        "ranks": [
          1
        ],
        "reasons": [
          "missing Required_Fact regex 'People\\\\s+team'"
        ]
      },
      {
        "answer_passed": false,
        "citation_correct": true,
        "cited": [
          [
            "all-employee-handbook",
            "5-4-home-office-support"
          ]
        ],
        "hit": true,
        "question_id": 16,
        "ranks": [
          1
        ],
        "reasons": [
          "missing Required_Fact regex '30\\\\s*USD|\\\\$\\\\s*30|USD\\\\s*30'"
        ]
      },
      {
        "answer_passed": true,
        "citation_correct": true,
        "cited": [
          [
            "all-employee-handbook",
            "6-6-performance-improvement-plans"
          ]
        ],
        "hit": true,
        "question_id": 17,
        "ranks": [
          1
        ],
        "reasons": []
      },
      {
        "answer_passed": true,
        "citation_correct": true,
        "cited": [
          [
            "all-employee-handbook",
            "7-4-tuition-support-for-degrees"
          ]
        ],
        "hit": true,
        "question_id": 18,
        "ranks": [
          1
        ],
        "reasons": []
      },
      {
        "answer_passed": false,
        "citation_correct": true,
        "cited": [
          [
            "all-employee-handbook",
            "8-3-retirement-savings"
          ]
        ],
        "hit": true,
        "question_id": 19,
        "ranks": [
          1
        ],
        "reasons": [
          "missing Required_Fact regex 'immediate'",
          "missing Required_Fact regex 'probation'"
        ]
      },
      {
        "answer_passed": false,
        "citation_correct": true,
        "cited": [
          [
            "all-employee-handbook",
            "8-5-employee-assistance-programme"
          ]
        ],
        "hit": true,
        "question_id": 20,
        "ranks": [
          1
        ],
        "reasons": [
          "missing Required_Fact regex '\\\\b5100\\\\b'"
        ]
      },
      {
        "answer_passed": true,
        "citation_correct": true,
        "cited": [
          [
            "all-employee-handbook",
            "9-2-laptop-refresh"
          ]
        ],
        "hit": true,
        "question_id": 21,
        "ranks": [
          1
        ],
        "reasons": []
      },
      {
        "answer_passed": true,
        "citation_correct": true,
        "cited": [
          [
            "all-employee-handbook",
            "22-2-pune-office"
          ],
          [
            "all-employee-handbook",
            "10-3-assembly-points"
          ]
        ],
        "hit": true,
        "question_id": 22,
        "ranks": [
          2
        ],
        "reasons": []
      },
      {
        "answer_passed": true,
        "citation_correct": true,
        "cited": [
          [
            "all-employee-handbook",
            "11-5-data-classification"
          ]
        ],
        "hit": true,
        "question_id": 23,
        "ranks": [
          1
        ],
        "reasons": []
      },
      {
        "answer_passed": false,
        "citation_correct": true,
        "cited": [
          [
            "all-employee-handbook",
            "19-4-on-call-allowance"
          ]
        ],
        "hit": true,
        "question_id": 24,
        "ranks": [
          1
        ],
        "reasons": [
          "missing Required_Fact regex '\\\\b4\\\\s+hours'",
          "missing Required_Fact regex '\\\\b2\\\\s+hours'"
        ]
      },
      {
        "answer_passed": true,
        "citation_correct": true,
        "cited": [
          [
            "all-employee-handbook",
            "20-3-the-referral-programme"
          ]
        ],
        "hit": true,
        "question_id": 25,
        "ranks": [
          1
        ],
        "reasons": []
      },
      {
        "answer_passed": true,
        "citation_correct": true,
        "cited": [
          [
            "all-employee-handbook",
            "21-2-relocation-package"
          ],
          [
            "all-employee-handbook",
            "21-3-repayment"
          ]
        ],
        "hit": true,
        "question_id": 26,
        "ranks": [
          1,
          2
        ],
        "reasons": []
      },
      {
        "answer_passed": true,
        "citation_correct": true,
        "cited": [
          [
            "all-employee-handbook",
            "8-6-cafeteria-and-refreshments"
          ],
          [
            "all-employee-handbook",
            "22-3-singapore-office"
          ]
        ],
        "hit": true,
        "question_id": 27,
        "ranks": [
          2
        ],
        "reasons": []
      },
      {
        "answer_passed": true,
        "citation_correct": true,
        "cited": [
          [
            "all-employee-handbook",
            "23-5-volunteering"
          ]
        ],
        "hit": true,
        "question_id": 28,
        "ranks": [
          1
        ],
        "reasons": []
      },
      {
        "answer_passed": true,
        "citation_correct": true,
        "cited": [
          [
            "all-employee-handbook",
            "24-2-manager-essentials-training"
          ]
        ],
        "hit": true,
        "question_id": 29,
        "ranks": [
          1
        ],
        "reasons": []
      },
      {
        "answer_passed": true,
        "citation_correct": true,
        "cited": [
          [
            "all-employee-handbook",
            "18-8-redundancy-and-restructuring"
          ]
        ],
        "hit": true,
        "question_id": 30,
        "ranks": [
          1
        ],
        "reasons": []
      },
      {
        "answer_passed": true,
        "citation_correct": true,
        "cited": [
          [
            "all-employee-handbook",
            "19-8-after-the-incident"
          ],
          [
            "all-incident-runbook",
            "post-incident-review"
          ]
        ],
        "hit": true,
        "question_id": 31,
        "ranks": [
          1
        ],
        "reasons": []
      },
      {
        "answer_passed": true,
        "citation_correct": true,
        "cited": [
          [
            "all-employee-handbook",
            "3-6-notice-periods"
          ]
        ],
        "hit": true,
        "question_id": 32,
        "ranks": [
          1
        ],
        "reasons": []
      },
      {
        "answer_passed": false,
        "citation_correct": false,
        "cited": [
          [
            "all-employee-handbook",
            "26-3-security-and-safety"
          ]
        ],
        "hit": true,
        "question_id": 33,
        "ranks": [
          3,
          5
        ],
        "reasons": [
          "Citation_Requirement 1 not met",
          "Citation_Requirement 2 not met"
        ]
      },
      {
        "answer_passed": true,
        "citation_correct": true,
        "cited": [
          [
            "all-employee-handbook",
            "3-5-probation"
          ],
          [
            "all-employee-handbook",
            "26-4-people-processes"
          ],
          [
            "all-employee-handbook",
            "27-4-appendix-d-quick-reference-of-key-numbers"
          ]
        ],
        "hit": true,
        "question_id": 34,
        "ranks": [
          1
        ],
        "reasons": []
      },
      {
        "answer_passed": false,
        "citation_correct": true,
        "cited": [
          [
            "all-incident-runbook",
            "escalation"
          ],
          [
            "all-employee-handbook",
            "19-3-response-commitments"
          ]
        ],
        "hit": true,
        "question_id": 35,
        "ranks": [
          1
        ],
        "reasons": [
          "missing Required_Fact regex '\\\\b(5|five)\\\\s+minutes'"
        ]
      }
    ]
  },
  "generated_at": "2026-12-01T15:08:29.064224+00:00",
  "manifest_check": {
    "chapter": {
      "chunking_strategy": "chapter",
      "counts": {
        "chunks": 68,
        "dimensions": 384,
        "documents": 11,
        "sections": 264
      },
      "embedder_id": "BAAI/bge-small-en-v1.5",
      "embedder_revision": "main",
      "fingerprint": "4b4f0f5b169f3c9cb30b0f98f92a95005196674c2279596e3248576f4331d899",
      "manifest_version": 1,
      "reranker_id": "cross-encoder/ms-marco-MiniLM-L-6-v2",
      "reranker_revision": "main",
      "threads": 0
    },
    "only_chunking_strategy_differs": true,
    "subsection": {
      "chunking_strategy": "subsection",
      "counts": {
        "chunks": 237,
        "dimensions": 384,
        "documents": 11,
        "sections": 264
      },
      "embedder_id": "BAAI/bge-small-en-v1.5",
      "embedder_revision": "main",
      "fingerprint": "db8b63b3c8e47f8ac74d9f8076b86d636f2796376b059ad44cfcdd557744e060",
      "manifest_version": 1,
      "reranker_id": "cross-encoder/ms-marco-MiniLM-L-6-v2",
      "reranker_revision": "main",
      "threads": 0
    }
  },
  "per_question": {
    "31": {
      "chapter": {
        "answer_passed": true,
        "citation_correct": true,
        "cited": [
          [
            "all-incident-runbook",
            "post-incident-review"
          ]
        ],
        "hit": true,
        "question_id": 31,
        "ranks": [
          1
        ],
        "reasons": []
      },
      "subsection": {
        "answer_passed": true,
        "citation_correct": true,
        "cited": [
          [
            "all-employee-handbook",
            "19-8-after-the-incident"
          ],
          [
            "all-incident-runbook",
            "post-incident-review"
          ]
        ],
        "hit": true,
        "question_id": 31,
        "ranks": [
          1
        ],
        "reasons": []
      }
    },
    "35": {
      "chapter": {
        "answer_passed": false,
        "citation_correct": true,
        "cited": [
          [
            "all-incident-runbook",
            "escalation"
          ]
        ],
        "hit": true,
        "question_id": 35,
        "ranks": [
          1
        ],
        "reasons": [
          "missing Required_Fact regex '\\\\b(5|five)\\\\s+minutes'"
        ]
      },
      "subsection": {
        "answer_passed": false,
        "citation_correct": true,
        "cited": [
          [
            "all-incident-runbook",
            "escalation"
          ],
          [
            "all-employee-handbook",
            "19-3-response-commitments"
          ]
        ],
        "hit": true,
        "question_id": 35,
        "ranks": [
          1
        ],
        "reasons": [
          "missing Required_Fact regex '\\\\b(5|five)\\\\s+minutes'"
        ]
      }
    }
  },
  "questions": [
    15,
    16,
    17,
    18,
    19,
    20,
    21,
    22,
    23,
    24,
    25,
    26,
    27,
    28,
    29,
    30,
    31,
    32,
    33,
    34,
    35
  ],
  "strategies": {
    "chapter": {
      "chunking_strategy": "chapter",
      "citation_accuracy": 0.7619047619047619,
      "hit_at_5_share": 0.7142857142857143,
      "questions": 21
    },
    "subsection": {
      "chunking_strategy": "subsection",
      "citation_accuracy": 0.9523809523809523,
      "hit_at_5_share": 1.0,
      "questions": 21
    }
  }
}
```

## Latency

| Call | Count | Median ms | p95 ms | Budget ms | Within budget |
|---|---|---|---|---|---|
| ask | 46 | 3701.6463 | 7346.2638 | 30000.0 | True |
| search_knowledge | 36 | 601.7762 | 827.5194 | 3000.0 | True |
| get_document_section | 60 | 11.3066 | 22.2589 | 500.0 | True |
| list_sources | 3 | 9.8867 | 11.7291 | 500.0 | True |

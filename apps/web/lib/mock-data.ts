export const datasetColumns = [
  {
    name: "customer_id",
    type: "string",
    nulls: "0%",
    unique: "2.4M",
    sample: "c_9f3a2c84",
  },
  { name: "churn_label", type: "int8", nulls: "0%", unique: "2", sample: "0" },
  {
    name: "churn_score",
    type: "float32",
    nulls: "0.1%",
    unique: "1,001",
    sample: "0.8421",
  },
  {
    name: "tenure_months",
    type: "int16",
    nulls: "0%",
    unique: "72",
    sample: "14",
  },
  {
    name: "contract_type",
    type: "string",
    nulls: "0%",
    unique: "3",
    sample: "Month-to-month",
  },
  {
    name: "payment_method",
    type: "string",
    nulls: "0%",
    unique: "4",
    sample: "Credit card",
  },
  {
    name: "monthly_charges",
    type: "float32",
    nulls: "0%",
    unique: "1,587",
    sample: "79.85",
  },
  {
    name: "total_charges",
    type: "float32",
    nulls: "0.3%",
    unique: "23,145",
    sample: "1,265.45",
  },
  {
    name: "open_tickets",
    type: "int16",
    nulls: "0%",
    unique: "23",
    sample: "1",
  },
  {
    name: "last_ticket_days",
    type: "int16",
    nulls: "8.7%",
    unique: "120",
    sample: "15",
  },
  {
    name: "nps_score",
    type: "int8",
    nulls: "12.4%",
    unique: "11",
    sample: "8",
  },
  {
    name: "email_opt_in",
    type: "boolean",
    nulls: "0%",
    unique: "2",
    sample: "true",
  },
]

export const healthColumns = [
  ["nps_score", 72],
  ["last_ticket_days", 51],
  ["total_charges", 18],
  ["churn_score", 8],
] as const

export const cohortRows = [
  ["Manufacturing", "$1M–$5M", "342", "7.8%", "+3.6pp"],
  ["Retail", "$1M–$5M", "287", "6.4%", "+2.9pp"],
  ["Tech Services", "$5M–$20M", "198", "5.9%", "+2.4pp"],
  ["Financial Services", "$5M–$20M", "163", "4.1%", "+1.3pp"],
  ["Healthcare", "$1M–$5M", "154", "3.2%", "+0.7pp"],
] as const

export const executionSteps = [
  ["Validate data freshness & quality", "complete"],
  ["Compute churn trend & cohorts", "complete"],
  ["Slice by segment & account attributes", "complete"],
  ["Identify top drivers", "running"],
  ["Correlate product usage changes", "queued"],
  ["Summarize findings & actions", "queued"],
] as const

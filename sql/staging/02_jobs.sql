-- Jobs, operations, materials and the sales-order demand each job builds for.

CREATE OR REPLACE VIEW stg_jobs AS
SELECT JobNum AS job_num, PartNum AS part_num, ProdQty::DOUBLE AS prod_qty,
       QtyCompleted::DOUBLE AS qty_completed, StartDate::DATE AS start_date,
       ReqDueDate::DATE AS req_due_date, DueDate::DATE AS due_date,
       JobReleased::BOOLEAN AS released, JobComplete::BOOLEAN AS complete,
       JobCompletionDate::DATE AS completion_date, JobClosed::BOOLEAN AS closed,
       ClosedDate::DATE AS closed_date, nullif(CommentText, '') AS comment
FROM raw_jobs;

CREATE OR REPLACE VIEW stg_job_demand AS
SELECT JobProd_JobNum AS job_num, JobProd_OrderNum::INTEGER AS order_num,
       JobProd_OrderLine::INTEGER AS order_line, JobProd_OrderRelNum::INTEGER AS order_rel_num,
       JobProd_ProdQty::DOUBLE AS demand_qty
FROM raw_job_demand;

CREATE OR REPLACE VIEW stg_job_operations AS
SELECT JobOper_JobNum AS job_num, JobOper_AssemblySeq::INTEGER AS assembly_seq,
       JobOper_OprSeq::INTEGER AS opr_seq, JobOper_OpCode AS op_code,
       JobOper_ResourceGrpID AS resource_grp_id,
       JobOper_EstSetHours::DOUBLE AS est_setup_hrs, JobOper_EstProdHours::DOUBLE AS est_prod_hrs,
       JobOper_ProdStandard::DOUBLE AS prod_standard,   -- hours per piece (StdFormat HP)
       JobOper_StdFormat AS std_format, JobOper_RunQty::DOUBLE AS run_qty,
       JobOper_QtyCompleted::DOUBLE AS qty_completed, JobOper_OpComplete::BOOLEAN AS op_complete,
       JobOper_ActSetupHours::DOUBLE AS act_setup_hrs, JobOper_ActProdHours::DOUBLE AS act_prod_hrs
FROM raw_job_operations;

CREATE OR REPLACE VIEW stg_job_materials AS
SELECT JobMtl_JobNum AS job_num, JobMtl_AssemblySeq::INTEGER AS assembly_seq,
       JobMtl_MtlSeq::INTEGER AS mtl_seq, JobMtl_PartNum AS part_num,
       JobMtl_QtyPer::DOUBLE AS qty_per, JobMtl_RequiredQty::DOUBLE AS required_qty,
       JobMtl_IssuedQty::DOUBLE AS issued_qty, JobMtl_EstUnitCost::DOUBLE AS est_unit_cost
FROM raw_job_materials;

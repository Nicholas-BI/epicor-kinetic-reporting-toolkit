-- Transactions: labor, shipments, inventory movements and on-hand.

CREATE OR REPLACE VIEW stg_labor AS
SELECT LaborDtl_LaborDtlSeq::BIGINT AS labor_dtl_seq, LaborDtl_EmployeeNum AS emp_id,
       LaborDtl_ClockInDate::DATE AS labor_date,
       LaborDtl_LaborType AS labor_type,          -- P production, S setup, I indirect
       nullif(LaborDtl_JobNum, '') AS job_num, LaborDtl_AssemblySeq::INTEGER AS assembly_seq,
       LaborDtl_OprSeq::INTEGER AS opr_seq, LaborDtl_ResourceGrpID AS resource_grp_id,
       nullif(LaborDtl_IndirectCode, '') AS indirect_code,
       LaborDtl_LaborHrs::DOUBLE AS labor_hrs, LaborDtl_BurdenHrs::DOUBLE AS burden_hrs,
       LaborDtl_LaborQty::DOUBLE AS labor_qty,
       LaborDtl_LaborHrs * LaborDtl_LaborRate AS labor_cost,
       LaborDtl_BurdenHrs * LaborDtl_BurdenRate AS burden_cost
FROM raw_labor_detail;

CREATE OR REPLACE VIEW stg_order_releases AS
SELECT OrderHed_OrderNum::INTEGER AS order_num, OrderDtl_OrderLine::INTEGER AS order_line,
       OrderRel_OrderRelNum::INTEGER AS order_rel_num, OrderHed_CustNum::INTEGER AS cust_num,
       OrderHed_OrderDate::DATE AS order_date, OrderDtl_PartNum AS part_num,
       OrderDtl_UnitPrice::DOUBLE AS unit_price, OrderRel_OurReqQty::DOUBLE AS req_qty,
       OrderRel_ReqDate::DATE AS req_date,        -- the date promised to ship
       OrderRel_NeedByDate::DATE AS need_by_date, OrderRel_OpenRelease::BOOLEAN AS open_release
FROM raw_order_releases;

CREATE OR REPLACE VIEW stg_shipments AS
SELECT ShipHead_PackNum::INTEGER AS pack_num, ShipDtl_PackLine::INTEGER AS pack_line,
       ShipHead_ShipDate::DATE AS ship_date, ShipHead_CustNum::INTEGER AS cust_num,
       ShipDtl_OrderNum::INTEGER AS order_num, ShipDtl_OrderLine::INTEGER AS order_line,
       ShipDtl_OrderRelNum::INTEGER AS order_rel_num, ShipDtl_PartNum AS part_num,
       ShipDtl_OurInventoryShipQty::DOUBLE AS ship_qty, nullif(ShipDtl_JobNum, '') AS job_num
FROM raw_shipments;

-- TranQty is a magnitude; the transaction type says which way stock moved.
-- ADJ-QTY carries its own sign.
CREATE OR REPLACE VIEW stg_part_tran AS
SELECT PartTran_TranNum::BIGINT AS tran_num, PartTran_TranDate::DATE AS tran_date,
       PartTran_PartNum AS part_num, PartTran_WareHouseCode AS warehouse_code,
       PartTran_TranType AS tran_type, PartTran_TranQty::DOUBLE AS tran_qty,
       CASE WHEN PartTran_TranType IN ('PUR-STK', 'MFG-STK') THEN PartTran_TranQty
            WHEN PartTran_TranType IN ('STK-MTL', 'STK-CUS') THEN -PartTran_TranQty
            WHEN PartTran_TranType = 'ADJ-QTY' THEN PartTran_TranQty
            ELSE 0 END::DOUBLE AS signed_qty,
       PartTran_MtlUnitCost::DOUBLE AS mtl_unit_cost, nullif(PartTran_JobNum, '') AS job_num,
       nullif(PartTran_OrderNum, 0) AS order_num, nullif(PartTran_PackNum, 0) AS pack_num
FROM raw_part_tran;

CREATE OR REPLACE VIEW stg_on_hand AS
SELECT PartWhse_PartNum AS part_num, PartWhse_WarehouseCode AS warehouse_code,
       PartWhse_OnHandQty::DOUBLE AS on_hand_qty
FROM raw_on_hand;

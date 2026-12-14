-- Master data. Business-object services return plain Kinetic field names;
-- this layer renames to snake_case and sets types, nothing else.

CREATE OR REPLACE VIEW stg_customers AS
SELECT CustNum::INTEGER AS cust_num, CustID AS cust_id, Name AS customer_name, State AS state
FROM raw_customers;

CREATE OR REPLACE VIEW stg_parts AS
SELECT PartNum AS part_num, PartDescription AS description,
       TypeCode AS type_code,                 -- M = manufactured, P = purchased
       ClassID AS class_id, IUM AS ium, UnitPrice::DOUBLE AS unit_price,
       StdMaterialCost::DOUBLE AS std_material_cost, StdLaborCost::DOUBLE AS std_labor_cost,
       StdBurdenCost::DOUBLE AS std_burden_cost,
       (StdMaterialCost + StdLaborCost + StdBurdenCost)::DOUBLE AS std_cost,
       InActive::BOOLEAN AS inactive
FROM raw_parts;

CREATE OR REPLACE VIEW stg_resource_groups AS
SELECT ResourceGrpID AS resource_grp_id, Description AS description,
       LaborRate::DOUBLE AS labor_rate, BurdenRate::DOUBLE AS burden_rate
FROM raw_resource_groups;

CREATE OR REPLACE VIEW stg_employees AS
SELECT EmpID AS emp_id, FirstName || ' ' || left(LastName, 1) || '.' AS employee_name,
       ResourceGrpID AS resource_grp_id, HireDate::DATE AS hire_date, EmpStatus = 'A' AS active
FROM raw_employees;

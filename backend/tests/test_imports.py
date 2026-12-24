"""FR-10: CSV import and export."""
import json

PRODUCTS = "Item Code,Item Name,Rate,GST %\nIBU-400,Ibuprofen,22.10,5\nBAD CODE!,Broken,1,5\nVITC,Vitamin C,abc,5\n"


def send(tenant, entity, text, commit=True, role="owner", **extra):
    return tenant.as_(role).post("/api/imports", data={"entity": entity, "source_system": "Tally", "commit": str(commit).lower(), **extra},
                                 files={"file": ("in.csv", text.encode(), "text/csv")})


def test_errors_are_reported_by_row_and_good_rows_land(tenant):
    result = send(tenant, "products", PRODUCTS).json()
    assert (result["rows"], result["created"]) == (3, 1)
    assert [(e["row"], e["column"]) for e in result["errors"]] == [(3, "Item Code"), (4, "Rate")]


def test_a_preview_changes_nothing(tenant):
    assert send(tenant, "products", PRODUCTS, commit=False).json()["created"] == 1
    assert not [p for p in tenant.as_("owner").get("/api/products").json() if p["sku"] == "IBU-400"]


def test_importing_twice_changes_nothing(tenant):
    files = {
        "products": "sku,name,unit_price\nIBU-400,Ibuprofen,22.10\n",
        "customers": "code,name,credit_limit,licence_no,licence_expiry\nC-9,Nine Medicals,40000,DL-9,31/12/2029\n",
        "batches": "sku,batch_no,expiry,quantity\nIBU-400,I-1,2029-05-31,90\n",
        "invoices": "invoice_no,customer_code,invoice_date,amount,outstanding\nT-1,C-9,01/12/2026,1000,400\n"}
    for entity, text in files.items():
        assert send(tenant, entity, text).json()["created"] == 1, entity
    before = tenant.sql("SELECT (SELECT count(*) FROM stock_movement) AS m, (SELECT count(*) FROM invoice_entry) AS e")
    for entity, text in files.items():
        again = send(tenant, entity, text).json()
        assert (again["created"], again["updated"], again["unchanged"], again["conflicts"]) == (0, 0, 1, []), entity
    assert tenant.sql("SELECT (SELECT count(*) FROM stock_movement) AS m, (SELECT count(*) FROM invoice_entry) AS e") == before
    invoice = next(i for i in tenant.as_("owner").get("/api/invoices").json() if i["invoice_no"] == "T-1")
    assert invoice["outstanding"] == "400.00"


def test_an_old_extract_cannot_overwrite_stock_or_credit(tenant):
    result = send(tenant, "batches", "sku,batch_no,expiry,quantity\nCTZ-10,C0901,2030-01-01,5\n").json()
    assert len(result["conflicts"]) == 2
    assert tenant.stock("CTZ-10")["on_hand"] == 600
    result = send(tenant, "customers", "code,name,credit_limit\nCUST-01,Example Medicals,9999999\n").json()
    assert "credit_limit" in result["conflicts"][0]["reason"]
    assert tenant.sql("SELECT credit_limit FROM party WHERE code='CUST-01'")[0]["credit_limit"] == 100000


def test_unmatched_columns_come_back_with_the_choices(tenant):
    text = "Artikel,Bezeichnung,Preis\nX-1,Thing,3\n"
    error = send(tenant, "products", text).json()["error"]
    assert error["code"] == "bad_mapping" and set(error["details"]["missing"]) == {"sku", "name", "unit_price"}
    mapping = json.dumps({"sku": "Artikel", "name": "Bezeichnung", "unit_price": "Preis"})
    assert send(tenant, "products", text, mapping=mapping).json()["created"] == 1
    assert send(tenant, "products", text).json()["unchanged"] == 1  # the mapping is remembered


def test_exports_cannot_carry_formulas(tenant):
    tenant.owner_sql("UPDATE party SET name='=HYPERLINK(\"http://x\")' WHERE code='CUST-01'")
    text = tenant.as_("owner").get("/api/exports/receivables.csv").text
    assert "'=HYPERLINK" in text and ",=HYPERLINK" not in text.replace('"', "")

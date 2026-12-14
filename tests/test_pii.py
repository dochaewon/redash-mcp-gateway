from redash_mcp_gateway.pii import mask_rows, scrub_text


def test_column_rules():
    cols = ["id", "name", "phone", "email", "birth_date", "address", "car_model"]
    rows = [{
        "id": 7, "name": "홍길동", "phone": "010-1234-5678", "email": "gildong@example.com",
        "birth_date": "1990-05-17", "address": "서울특별시 강남구 테헤란로 123",
        "car_model": "그랜저",
    }]
    masked, report = mask_rows(cols, rows)
    m = masked[0]
    assert m["id"] == 7
    assert m["name"] == "홍*동"
    assert m["phone"] == "010-****-5678"
    assert m["email"] == "g***@example.com"
    assert m["birth_date"] == "1990-**-**"
    assert m["address"] == "서울특별시 강남구 ***"
    assert m["car_model"] == "그랜저"          # not personal data, untouched
    assert {"name", "phone", "email", "birth_date", "address"} <= report.masked_columns


def test_free_text_is_scrubbed():
    text = "배우자 번호로 연락 요청 010-9876-5432, 메일 kim@corp.co.kr, 주민 900101-1234567"
    out = scrub_text(text)
    assert "9876" not in out and "kim@" not in out and "1234567" not in out
    assert "010-****-5432" in out
    assert "900101-1******" in out


def test_aliased_columns_still_masked():
    masked, _ = mask_rows(["customer_name", "customer_phone"],
                          [{"customer_name": "이서연", "customer_phone": "01012345678"}])
    assert masked[0]["customer_name"] == "이*연"
    assert masked[0]["customer_phone"] == "010-****-5678"


def test_extra_columns_from_config():
    masked, _ = mask_rows(["plate_no"], [{"plate_no": "12가3456"}], extra_pii_columns=["plate_no"])
    assert masked[0]["plate_no"] == "***"


def test_non_pii_names_untouched():
    masked, report = mask_rows(["dealer_name", "car_name"],
                               [{"dealer_name": "한빛모터스 1호점", "car_name": "EV6"}])
    assert masked[0] == {"dealer_name": "한빛모터스 1호점", "car_name": "EV6"}
    assert report.masked_values == 0

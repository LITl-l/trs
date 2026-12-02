from trs.tags import parse_tags


def test_tags_on_one_line_split_at_the_next_tag():
    assert parse_tags("@factor 権限 @status fixed @basis SRC-1 §2.1") == {
        "factor": ["権限"], "status": ["fixed"], "basis": ["SRC-1 §2.1"],
    }


def test_repeated_tags_accumulate_and_stop_at_newline():
    doc = "@rule R-02 @ears unwanted\n保存中に通信が失敗した場合…\n@basis SRC-1 §4.3"
    assert parse_tags(doc) == {"rule": ["R-02"], "ears": ["unwanted"], "basis": ["SRC-1 §4.3"]}


def test_no_tags():
    assert parse_tags("未定義: どの AC も当たらない入力") == {}

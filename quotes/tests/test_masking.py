from app import masking


def test_mask_helpers_keep_shape(monkeypatch):
    monkeypatch.setattr(masking, '_enabled', True)
    assert masking.mask_phone('13800138000') == '138******00'
    assert masking.mask_phone('021-00000001') == '021-******01'
    assert masking.mask_phone('123') == '***'
    assert masking.mask_phone('') == ''
    assert masking.mask_email('chen@example.com') == 'c***@e***.com'
    assert masking.mask_email('a@mail.corp.com') == 'a*@m***.c***.com'
    assert masking.mask_email('not-an-email') == 'n***'
    assert masking.mask_email('') == ''
    assert masking.mask_supplier('') == ''


def test_mask_helpers_disabled(monkeypatch):
    monkeypatch.setattr(masking, '_enabled', False)
    assert masking.mask_phone('13800138000') == '13800138000'
    assert masking.mask_email('chen@example.com') == 'chen@example.com'


def test_company_ref_stable_and_opaque():
    assert masking.company_ref('示例公司') == masking.company_ref(' 示例公司 ')
    assert masking.company_ref('示例公司') != masking.company_ref('另一家公司')
    assert '示例' not in masking.company_ref('示例公司')

"""E2E browser acceptance against an isolated running demo."""
import os,time,uuid
import httpx
from playwright.sync_api import sync_playwright,expect
BASE=os.environ.get('PAYFLOW_BROWSER_URL','http://127.0.0.1:8804')
PASSWORD=os.environ['PAYFLOW_DEMO_PASSWORD']
ORDER='BROWSER-'+uuid.uuid4().hex[:12]
def main():
    with sync_playwright() as pw:
        kw={'headless':True,'args':['--no-sandbox']}
        if os.environ.get('PLAYWRIGHT_CHROMIUM_EXECUTABLE'):kw['executable_path']=os.environ['PLAYWRIGHT_CHROMIUM_EXECUTABLE']
        browser=pw.chromium.launch(**kw);page=browser.new_page(viewport={'width':1280,'height':800})
        errors=[];page.on('pageerror',lambda e:errors.append(str(e)))
        page.goto(BASE);page.locator('#login-name').fill('merchant-a');page.locator('#login-pass').fill(PASSWORD);page.get_by_role('button',name='Войти').click()
        expect(page.locator('#merchant')).to_be_visible()
        page.locator('#order').fill(ORDER);page.locator('#amount').fill('1000');page.get_by_role('button',name='Создать',exact=True).click()
        expect(page.locator('#detail h2')).to_have_text(ORDER)
        def command(kind,amount=None,scenario='ok',status=None):
            f=page.locator('#detail form');expect(f).to_be_visible(timeout=10000)
            f.get_by_label('Операция').select_option(kind)
            if amount is not None:f.get_by_label('Сумма',exact=True).fill(str(amount))
            f.get_by_label('Сценарий симуляции').select_option(scenario)
            f.get_by_role('button',name='Отправить команду').click()
            if status:expect(page.locator('#detail .heading .badge')).to_have_text(status,timeout=20000)
        command('AUTHORIZE',status='Авторизован')
        command('CAPTURE',800,'lost_response','Списан')
        command('REFUND',200,'duplicate_event','Частичный возврат')
        command('REFUND',200)
        expect(page.locator('#detail .metric').filter(has_text='Возвращено').locator('b')).to_have_text('400,00 ₽',timeout=20000)
        # Exact journal and confirmed amounts via merchant API.
        with httpx.Client(base_url=BASE,auth=('merchant-a',PASSWORD),trust_env=False) as client:
            response=client.get('/api/payments',params={'order_ref':ORDER});response.raise_for_status()
            pay=response.json()['items'][0];assert pay['captured_minor']==80000 and pay['refunded_minor']==40000 and pay['pending_refund_minor']==0
            journal=client.get(f"/api/payments/{pay['id']}/journal").json()['items'];assert len(journal)==3 and all(len(e['postings'])==2 for e in journal)
        page.set_viewport_size({'width':390,'height':844})
        if not page.evaluate('document.documentElement.scrollWidth <= innerWidth'):
            print(page.evaluate("Array.from(document.querySelectorAll('*')).filter(e=>e.getBoundingClientRect().right>innerWidth+1).map(e=>[e.tagName,e.id,e.className,e.getBoundingClientRect().right])"))
            page.screenshot(path='/tmp/payflow-overflow.png',full_page=True)
            raise AssertionError('horizontal overflow')
        page.locator('#logout').click();page.locator('#login-name').fill('finance');page.locator('#login-pass').fill(PASSWORD);page.get_by_role('button',name='Войти').click()
        expect(page.locator('#finance')).to_be_visible();page.locator('#fetch-register').click();expect(page.locator('#register')).not_to_have_value('',timeout=10000)
        page.get_by_role('button',name='Сверить',exact=True).click();expect(page.locator('#recon-detail h2')).to_have_text('Результат сверки',timeout=15000)
        assert int(page.locator('#recon-detail .metrics .metric').filter(has_text='Совпадает').locator('b').inner_text()) >= 3
        if not page.evaluate('document.documentElement.scrollWidth <= innerWidth'):
            print(page.evaluate("Array.from(document.querySelectorAll('*')).filter(e=>e.getBoundingClientRect().right>innerWidth+1).map(e=>[e.tagName,e.id,e.className,e.getBoundingClientRect().right])"))
            page.screenshot(path='/tmp/payflow-overflow.png',full_page=True)
            raise AssertionError('horizontal overflow')
        assert not errors,errors
        browser.close()
    print('Browser: login, create, authorization, lost capture response, two refunds, journal, reconciliation and 390px mobile OK')
if __name__=='__main__':main()

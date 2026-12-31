"""Read only the stamped daily Shenzhen ETF size table; no workbook code execution."""
from datetime import date,timedelta
import io
import zipfile
from xml.etree import ElementTree as ET
from decimal import Decimal
from .storage import get

URL = 'https://www.szse.cn/api/report/ShowReport'
PAGE = 'https://www.szse.cn/market/fund/volume/etf/index.html'
NS = '{http://schemas.openxmlformats.org/spreadsheetml/2006/main}'


def parse(data,start,end,code='159915'):
    result={}
    with zipfile.ZipFile(io.BytesIO(data)) as book:
        sheet=book.getinfo('xl/worksheets/sheet1.xml')
        if sheet.file_size>64*1024*1024:
            raise ValueError('oversize sheet')
        with book.open(sheet) as stream:
            header=None
            for _,row in ET.iterparse(stream):
                if row.tag!=NS+'row':
                    continue
                fields={col.get('r','')[:1]:''.join(col.itertext()).strip() for col in row.findall(NS+'c')}
                row.clear()
                if header is None:
                    if (fields.get('A')!='日期' or fields.get('B')!='基金代码'
                        or fields.get('D')!='基金规模(份)'):
                        raise ValueError('unexpected table columns')
                    header=True
                elif fields.get('B')==code:
                    when=date.fromisoformat(fields['A']).isoformat()
                    value=int(Decimal(fields['D'].replace(',','')))
                    if not start<=when<=end or value<=0 or when in result:
                        raise ValueError('invalid dated shares')
                    result[when]=value
    if not result:
        raise ValueError('missing Shenzhen observations')
    return result


def fetch(day,lookback=8):
    start=(date.fromisoformat(day)-timedelta(days=lookback)).isoformat()
    payload=get(URL,params=dict(SHOWTYPE='xlsx',CATALOGID='scsj_fund_jjgm',TABKEY='tab1',
                                txtStart=start,txtEnd=day,jjlb='ETF'),referer=PAGE,timeout=15).content
    return parse(payload,start,day)

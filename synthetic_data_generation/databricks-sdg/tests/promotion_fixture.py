"""Small alternate-schema fixtures for causal commercial benefits."""
from copy import deepcopy
from datetime import date,datetime
from telco_synthetic_data_framework.generate import World
from telco_synthetic_data_framework.intake.ddl import spec_from_ddl
from telco_synthetic_data_framework.spec import complete_spec

def fixture():
    spec=complete_spec(spec_from_ddl('''
    CREATE TABLE people.person (key STRING PRIMARY KEY, joined TIMESTAMP NOT NULL, closed TIMESTAMP,
      segment STRING NOT NULL);
    CREATE TABLE catalog.plan (key STRING PRIMARY KEY, family STRING NOT NULL,
      available TIMESTAMP NOT NULL, withdrawn TIMESTAMP);
    CREATE TABLE catalog.rate (key STRING PRIMARY KEY, plan_id STRING NOT NULL REFERENCES catalog.plan(key),
      amount DECIMAL(12,2) NOT NULL, kind STRING NOT NULL, currency STRING NOT NULL, period STRING NOT NULL,
      available TIMESTAMP NOT NULL, withdrawn TIMESTAMP);
    CREATE TABLE holdings.product (key STRING PRIMARY KEY, owner STRING NOT NULL REFERENCES people.person(key),
      plan_id STRING NOT NULL REFERENCES catalog.plan(key), began TIMESTAMP NOT NULL, ended TIMESTAMP);
    CREATE TABLE holdings.version (key STRING PRIMARY KEY, product_id STRING NOT NULL REFERENCES holdings.product(key),
      plan_id STRING NOT NULL REFERENCES catalog.plan(key), began TIMESTAMP NOT NULL, ended TIMESTAMP);
    CREATE TABLE sales.purchase (key STRING PRIMARY KEY, owner STRING NOT NULL REFERENCES people.person(key),
      created TIMESTAMP NOT NULL, completed TIMESTAMP, status STRING NOT NULL);
    CREATE TABLE sales.item (key STRING PRIMARY KEY, purchase_id STRING NOT NULL REFERENCES sales.purchase(key),
      product_id STRING NOT NULL REFERENCES holdings.product(key), plan_id STRING NOT NULL REFERENCES catalog.plan(key),
      action STRING NOT NULL, status STRING NOT NULL, quantity INT NOT NULL);
    CREATE TABLE sales.offer (key STRING PRIMARY KEY, plan_id STRING REFERENCES catalog.plan(key),
      available TIMESTAMP NOT NULL, withdrawn TIMESTAMP, amount DECIMAL(12,2), percentage DECIMAL(5,2), months INT);
    CREATE TABLE sales.alteration (key STRING PRIMARY KEY, product_id STRING NOT NULL REFERENCES holdings.product(key),
      offer_id STRING REFERENCES sales.offer(key), began TIMESTAMP NOT NULL, ended TIMESTAMP,
      amount DECIMAL(12,2), percentage DECIMAL(5,2), kind STRING NOT NULL);
    CREATE TABLE finance.invoice (key STRING PRIMARY KEY, owner STRING NOT NULL REFERENCES people.person(key),
      issued TIMESTAMP NOT NULL, due DATE, period_start DATE, period_end DATE, total DECIMAL(12,2),
      tax DECIMAL(12,2), status STRING NOT NULL);
    CREATE TABLE finance.line (key STRING PRIMARY KEY, invoice_id STRING NOT NULL REFERENCES finance.invoice(key),
      product_id STRING REFERENCES holdings.product(key), amount DECIMAL(12,2) NOT NULL, kind STRING NOT NULL,
      period_start DATE, period_end DATE);
    ''',name='mapped-commercial-benefits'))
    enums={('people.person','segment'):['consumer','business'],('catalog.plan','family'):['mobile'],
           ('catalog.rate','kind'):['recurring'],('catalog.rate','currency'):['USD'],('catalog.rate','period'):['month'],
           ('sales.purchase','status'):['completed','failed','cancelled'],('sales.item','status'):['completed','failed'],
           ('sales.item','action'):['add','modify','delete'],('sales.alteration','kind'):['discount','waiver'],
           ('finance.invoice','status'):['open','paid'],('finance.line','kind'):['recurring','discount','tax']}
    for table in spec['tables']:
        for column in table['columns']:
            name=column['name']
            if name in {'joined','available','began'}:column['role']='start_time'
            if name in {'closed','withdrawn','ended','completed'}:column['role']='end_time'
            if name in {'created','issued'}:column['role']='created_at'
            if name=='segment':column['role']='category'
            if name=='amount' and table['name']!='finance.line':column['minimum']=0
            if (table['name'],name) in enums:column['allowed_values']=enums[table['name'],name]
    cfg={
      'source':{'table':'holdings.product','customer':'owner','offering':'plan_id','start':'began','end':'ended'},
      'history':{'table':'holdings.version','source':'product_id','offering':'plan_id','start':'began','end':'ended'},
      'order':{'table':'sales.purchase','customer':'owner','created':'created','completed':'completed','status':'status'},
      'item':{'table':'sales.item','order':'purchase_id','source':'product_id','offering':'plan_id','action':'action','status':'status','preset':{'quantity':1}},
      'promotion':{'table':'sales.offer','offering':'plan_id','start':'available','end':'withdrawn','amount':'amount','percentage':'percentage','months':'months'},
      'alteration':{'table':'sales.alteration','source':'product_id','promotion':'offer_id','start':'began','end':'ended','amount':'amount','percentage':'percentage','type':'kind'},
      'price':{'table':'catalog.rate','offering':'plan_id','amount':'amount','start':'available','end':'withdrawn','kind':'kind','currency':'currency','period':'period'},
      'family_path':'family','before_hours':[0,0],'completion_hours':[0,0],'order_share':1,
      'rules':[{'id':'consumer-activation','segments':['consumer'],'families':['mobile'],'events':['activation'],'acceptance':1,'promotion_ids':['FREE']},
               {'id':'consumer-upgrade','segments':['consumer'],'families':['mobile'],'events':['upgrade'],'acceptance':1,'promotion_ids':['UP']},
               {'id':'business-concession','segments':['business'],'families':['mobile'],'events':['activation','upgrade'],'acceptance':1,
                'concession':{'percentage':15,'months':6}}],
      'catalog_offers':[{'key':'FREE','plan_id':None,'available':'2020-01-01T00:00:00','withdrawn':None,'amount':None,'percentage':100,'months':1},
                        {'key':'UP','plan_id':None,'available':'2020-01-01T00:00:00','withdrawn':None,'amount':5,'percentage':None,'months':3}]}
    binding={'concepts':{
      'customer':{'table':'people.person','columns':{'id':'key','start':'joined','end':'closed','segment':'segment'}},
      'offering':{'table':'catalog.plan','columns':{'id':'key','start':'available','end':'withdrawn'}},
      'offering_rate':{'table':'catalog.rate','columns':{'id':'key','offering':'plan_id','amount':'amount','start':'available','end':'withdrawn'}},
      'subscription':{'table':'holdings.product','columns':{'id':'key','customer':'owner','offering':'plan_id','start':'began','end':'ended'}},
      'invoice':{'table':'finance.invoice','columns':{'id':'key','account':'owner','issued':'issued','due':'due','period_start':'period_start','period_end':'period_end','total':'total','tax':'tax','status':'status'}},
      'invoice_line':{'table':'finance.line','columns':{'id':'key','invoice':'invoice_id','subscription':'product_id','amount':'amount','type':'kind','period_start':'period_start','period_end':'period_end'}}},
      'parameters':{'commercial_promotions':cfg,'subscriptions_per_customer':1,'plan_change_group':'catalog.plan.family','extra_line_probability':0,'tax_rate':.1},
      'behaviors':[{'kind':'versions','table':'holdings.version','parent':'holdings.product','fields':{'value':'plan_id','start':'began','end':'ended'},
        'needs':['holdings.product','catalog.plan'],'choices':'catalog.plan','current_column':'plan_id','metadata':'plan_history','choice_validity':'at_start','require_current':True}],
      'effects':[{'type':'start_order','from':'holdings.product','order':'sales.purchase','item':'sales.item','share':1,'before_hours':[0,0],
                  'preset':{'status':'completed'},'item_preset':{'status':'completed','action':'add','quantity':1}}]}
    world=World(seed=34,start=date(2026,1,1),end=date(2026,3,31),customers=12,churn_share=0,
      volumes={'people.person':{'rows':12},'catalog.plan':{'rows':4},'catalog.rate':{'per':'catalog.plan','via':['plan_id'],'mean':1},
       'holdings.product':{'per':'people.person','via':['owner'],'mean':1},'holdings.version':{'per':'holdings.product','via':['product_id'],'mean':1},
       'sales.purchase':{'per':'people.person','via':['owner'],'mean':0},'sales.item':{'per':'sales.purchase','via':['purchase_id'],'mean':0},
       'sales.offer':{'per':'catalog.plan','via':['plan_id'],'mean':0},'sales.alteration':{'per':'holdings.product','via':['product_id'],'mean':0},
       'finance.invoice':{'per':'people.person','via':['owner'],'mean':1},'finance.line':{'per':'finance.invoice','via':['invoice_id'],'mean':1}})
    return spec,world,binding

def row(key,start,**values):
    return {'key':key,'__start':start,'__end':None,**values}

def source_data():
    spec,world,binding=fixture();early=datetime(2020,1,1);activation=datetime(2026,1,3);upgrade=datetime(2026,2,3)
    person=row('C',early,joined=early,closed=None,segment='consumer')
    product=row('P',activation,owner='C',plan_id='HIGH',began=activation,ended=None)
    data={table['name']:[] for table in spec['tables']}
    data.update({'people.person':[person],'holdings.product':[product],
      'catalog.plan':[row(key,early,family='mobile',available=early,withdrawn=None) for key in ['LOW','HIGH']],
      'catalog.rate':[row('R'+key,early,plan_id=key,amount=amount,kind='recurring',currency='USD',period='month',available=early,withdrawn=None) for key,amount in [('LOW',10),('HIGH',20)]],
      'holdings.version':[row('H1',activation,product_id='P',plan_id='LOW',began=activation,ended=upgrade),row('H2',upgrade,product_id='P',plan_id='HIGH',began=upgrade,ended=None)],
      'sales.offer':[row(offer['key'],early,**{key:(datetime.fromisoformat(value) if key in {'available','withdrawn'} and value else value) for key,value in offer.items() if key!='key'}) for offer in binding['parameters']['commercial_promotions']['catalog_offers']]})
    return spec,world,binding,data

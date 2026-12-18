"""Service-scoped business promises from owned customer-facing inventory."""
TABLES=[]
COLUMNS={'commercial.service_level_agreement':[
 'customer_facing_service_id STRING -> service.customer_facing_service | Explicit covered service, empty for a specification-scoped promise'
]}
SETTINGS={'commercial.service_level_agreement':{'table':{'completion_independent_of':['service.service_specification']},'columns':{'customer_facing_service_id':{'role':'foreign_key'}}}}
VOLUMES={'commercial.service_level_agreement':{'rows':0}}
BEHAVIORS=[{
 'kind':'records','table':'commercial.service_level_agreement','parent':'service.customer_facing_service',
 'parent_column':'customer_facing_service_id','needs':['service.customer_facing_service','commercial.agreement'],
 'fields':{},'lifetime':'inherit',
 'where':{'service_specification_id.specification_type':['customer_facing'],
          'product_id.customer_id.customer_segment':['small_business','enterprise','government','wholesale']},
 'source_paths':{'service_specification_id':'service_specification_id'},
 'reference_choices':{'agreement_id':{'table':'commercial.agreement','match':{'customer_id':'product_id.customer_id'},
     'effective_interval':{'start':'start_date','end':'end_date'},
     'where':{'agreement_type':['business_master_agreement','government_contract'],
              'agreement_status':['active','expired','terminated']},'required':True}},
}]

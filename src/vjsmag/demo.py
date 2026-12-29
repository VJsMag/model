from datetime import datetime, timezone, timedelta
from .evidence import Claim, Evidence, Review
from .policy import Grant
from .retrieval import Context, search
from .gateway import answer


def synthetic_demo() -> dict:
    now=datetime(2026,1,1,tzinfo=timezone.utc)
    e=Evidence("synthetic-demo","v1","section 1","Synthetic routing slate example.", "internal","1")
    c=Claim("demo-claim","Synthetic routing slate example.","fact","1")
    r=Review(c.id,e.id,"supported",True,"synthetic-reviewer")
    grants=tuple(Grant(e.source_ref,e.revision,"editor","demo",a,now+timedelta(days=1),True)
                 for a in ("index","retrieve","infer"))
    ctx=Context("editor","demo",now,grants)
    hits=search("routing slate",(c,),{e.id:e},(r,),ctx)
    initial=answer(hits,ctx)
    revoked=Context(ctx.role,ctx.purpose,ctx.now,ctx.grants,frozenset({e.source_ref}))
    return {"synthetic":True,"initial_status":initial.status,"citation_count":len(initial.cited_ids),
            "revoked_status":answer(hits,revoked).status,
            "revoked_retrieval_count":len(search("routing slate",(c,),{e.id:e},(r,),revoked)),
            "hosted_status":answer(hits,ctx,destination="hosted").status}

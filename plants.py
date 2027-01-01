import subprocess, sys, os, re
R=os.getcwd(); F=R+'/tests-e2e/src/upgrade.rs'
clean=subprocess.run(['git','-C',R,'show','HEAD:tests-e2e/src/upgrade.rs'],capture_output=True,text=True,check=True).stdout
START='''        let server = self.start_new(file, &data)?;
        if stage == Upgraded {'''
def sabotage(code):   # done by the new server directly after it opened the data
    return [(START, '''        let server = self.start_new(file, &data)?;
        let mut c = server.connect(std::time::Duration::from_secs(10))?;
        '''+code+'''
        drop(c);
        if stage == Upgraded {''')]
q=lambda *a: 'redis::cmd("%s")%s.query::<redis::Value>(&mut c).unwrap();'%(a[0],''.join('.arg(%s)'%repr_(x) for x in a[1:]))
def repr_(x): return 'r#"'+x+'"#'
EDGE='falkordb/falkorsemantic:edge'
LOST='''            with_live(&server, graph.name, |live| live.load(NEW_STATEMENT))'''
DROP='if graph.name == "%s" { live.update("DELETE DATA { %s }")?; }'
def first_write_loses(graph,statement): return [(LOST,'            with_live(&server, graph.name, |live| { live.load(NEW_STATEMENT)?; '+DROP%(graph,statement)+' Ok(()) })')]
def lose(name): return [(LOST, '            if graph.name == "%s" { continue; }\n'%name+LOST)]
STOP='''        server.stop()?;
        self.start_new(file, &self.copy(file, &data)?)'''
def gone(graph): return [(STOP, '        { let mut c = server.connect(std::time::Duration::from_secs(10))?; '+q('RDF.DELETE',graph,'<urn:new>','*','*')+' }\n'+STOP)]
KEYS="CREATE INDEX FOR (n:Literal) ON (n.__FalkorSemanticKey)"   # then the first write adds no keys
M={
'first-write-loses-number':('0.1.0',EDGE,first_write_loses('numbers','<urn:a> <urn:p> 123456789012345678901234567890')),
'first-write-loses-number-021':('0.2.1',EDGE,first_write_loses('numbers','<urn:a> <urn:p> 42')),
'first-write-loses-in-large-graph':('0.2.1',EDGE,first_write_loses('large_graph','<urn:s700> <urn:n> 700')),
'old-twice-lost':('0.1.0',EDGE,sabotage(q('GRAPH.QUERY','upgrade_statement_given_twice',"MATCH ({uri:'urn:a'})-[e]->({uri:'urn:b'}) DELETE e"))),
'old-twice-other':('0.1.0',EDGE,sabotage(q('RDF.DELETE','upgrade_statement_given_twice','<urn:a>','*','*')+q('RDF.INSERT','upgrade_statement_given_twice','<urn:a> <urn:p> <urn:c> .'))),
'old-array-lost':('0.1.0',EDGE,sabotage(q('GRAPH.QUERY','upgrade_collection',"MATCH (a {uri:'urn:a'}) SET a._unnamed = NULL"))),
'old-array-cut':('0.1.0',EDGE,sabotage(q('GRAPH.QUERY','upgrade_collection',"MATCH (a {uri:'urn:a'}) SET a._unnamed = [1,2]"))),
'old-collection-extra':('0.1.0',EDGE,sabotage(q('RDF.INSERT','upgrade_collection','<urn:a> <urn:wrong> "x" .'))),
'no-keys-in-numbers':('0.1.0',EDGE,sabotage(q('GRAPH.QUERY','upgrade_numbers',KEYS))),
'no-keys-in-large-graph':('0.1.0',EDGE,sabotage(q('GRAPH.QUERY','upgrade_large_graph',KEYS))),
'written-then-lost-in-collection':('0.1.0',EDGE,gone('upgrade_collection')),
'written-then-lost-in-given-twice':('0.1.0',EDGE,gone('upgrade_statement_given_twice')),
'lost-write-in-collection':('0.1.0',EDGE,lose('collection')),
'lost-write-in-given-twice':('0.1.0',EDGE,lose('statement_given_twice')),
'deleted-comes-back':('0.1.0',EDGE,sabotage(q('RDF.INSERT','upgrade_collection','<urn:deleted> <urn:p> <urn:a> .'))),
'deleted-comes-back-given-twice':('0.1.0',EDGE,sabotage(q('RDF.INSERT','upgrade_statement_given_twice','<urn:deleted> <urn:p> <urn:a> .'))),
'missing-graph':('0.2.1',EDGE,sabotage(q('RDF.GRAPH','DROP','upgrade_dates'))),
'changed-value':('0.2.1',EDGE,sabotage(q('GRAPH.QUERY','upgrade_numbers',"MATCH (l:Literal) WHERE l.value = '42' SET l.value = '43'"))),
'lost-prefix':('0.2.1',EDGE,sabotage(q('RDF.NAMESPACES','upgrade_numbers','REMOVE','added'))),
'lost-index':('0.2.1',EDGE,sabotage(q('GRAPH.QUERY','upgrade_large_graph','DROP INDEX FOR (n:Resource) ON (n.uri)'))),
'empty-rdb-file':('0.2.1',EDGE,[('Rdb => drop(fs::copy(from.join("dump.rdb"), to.join("dump.rdb"))?),','Rdb => fs::write(to.join("dump.rdb"), "")?,')]),
'rdb-file-without-data':('0.2.1',EDGE,[('Rdb => drop(fs::copy(from.join("dump.rdb"), to.join("dump.rdb"))?),','Rdb => (),')]),
'lost-index-of-named-graphs':('0.2.1',EDGE,sabotage(q('GRAPH.QUERY','upgrade_named_graph','DROP INDEX FOR ()-[r:`rdf:named`]-() ON (r.graph)'))),
'same-image-twice':('0.2.1','falkordb/falkorsemantic:0.2.1',[]),
'difference-no-longer-occurs':('0.2.1',EDGE,[('''        from: "0.1.0",
        files: &[Rdb, Aof],
        stages: &[Upgraded, Written],
        difference: KnownFailure {
            case: "collection",''','''        from: "0.2.1",
        files: &[Rdb, Aof],
        stages: &[Upgraded, Written],
        difference: KnownFailure {
            case: "collection",''')]),
'wrong-file':('0.1.0',EDGE,[('files: &[Aof],','files: &[Rdb],')]),
'aof-data-in-the-snapshot':('0.2.1',EDGE,[('        old.stop()?;','''        {
            let mut c = old.connect(std::time::Duration::from_secs(10))?;
            redis::cmd("BGREWRITEAOF").query::<redis::Value>(&mut c).unwrap();
            std::thread::sleep(std::time::Duration::from_secs(3));
        }
        old.stop()?;''')]),
'crash-in-a-listed-case':('0.1.0',EDGE,[('    let mut trig = graph.trig.clone();','''    if graph.name == "collection" {
        let _ = live.send::<redis::Value>(redis::cmd("DEBUG").arg("SEGFAULT"));
        let _ = live.send::<redis::Value>(redis::cmd("SHUTDOWN").arg("NOSAVE"));
    }
    let mut trig = graph.trig.clone();''')]),
'failed-start':('0.2.1',EDGE,[('Rdb => "--appendonly no",','Rdb => "--appendonly no --no-such-option 1",')]),
'timeout-in-a-listed-case':('0.1.0',EDGE,[('    let mut trig = graph.trig.clone();','''    if graph.name == "collection" {
        let mut slow = redis::cmd("GRAPH.RO_QUERY");
        slow.arg(live.graph()).arg("UNWIND range(1, 1000000000) AS x RETURN count(x)");
        live.send::<redis::Value>(slow.arg("TIMEOUT").arg(100))?;
    }
    let mut trig = graph.trig.clone();''')]),
}

SAYS={'first-write-loses-number':'numbers','first-write-loses-number-021':'numbers','first-write-loses-in-large-graph':'large_graph','old-twice-lost':'urn:b','old-twice-other':'urn:c','old-array-lost':'[1, 2, 3]','old-array-cut':'[1, 2, 3]','old-collection-extra':'[1, 2, 3]','no-keys-in-numbers':'SELECT * { ?s ?p ?o }','no-keys-in-large-graph':'SELECT * { ?s ?p ?o }','written-then-lost-in-collection':'urn:new','written-then-lost-in-given-twice':'urn:new',
'lost-write-in-collection':'urn:new','lost-write-in-given-twice':'urn:new',
'deleted-comes-back':'urn:deleted','deleted-comes-back-given-twice':'urn:deleted',
'missing-graph':'upgrade_dates','changed-value':'"43"','lost-prefix':'http://added/','lost-index':'no "Node By Index Scan"',
'empty-rdb-file':'the server stopped while starting','rdb-file-without-data':'empty key',
'lost-index-of-named-graphs':'no "Edge By Index Scan"','same-image-twice':'is the same image as',
'difference-no-longer-occurs':'listed as a known failure but now passes','wrong-file':'listed as a known failure but now passes',
'aof-data-in-the-snapshot':'is not empty, so its commands are not tested','crash-in-a-listed-case':'server lost',
'failed-start':'the server stopped while starting','timeout-in-a-listed-case':'timed out'}
assert set(SAYS)==set(M)
bad=[]; PART=int(sys.argv[1]); PARTS=4
if PART==0:
    # ff3be98 must miss the loss that the review bot describes, or this commit adds nothing.
    s=subprocess.run(['git','-C',R,'show','ff3be98:tests-e2e/src/upgrade.rs'],capture_output=True,text=True,check=True).stdout
    a='                live.load(NEW_STATEMENT)?;'
    assert s.count(a)==1; s=s.replace(a,a+DROP%('numbers','<urn:a> <urn:p> 42'))
    open(F,'w').write(s)
    r=subprocess.run([R+'/scripts/run-upgrade-tests.sh','0.2.1',EDGE],capture_output=True,text=True)
    print('OLD TEST ff3be98 with first-write-loses-number: exit',r.returncode,re.findall(r'(\d+ passed, \d+ known failures)',r.stdout),flush=True)
for name in list(M)[PART::PARTS]:
    old,new,edits=M[name]; s=clean
    for a,b in edits:
        assert s.count(a)==1,(name,s.count(a),a); s=s.replace(a,b)
    open(F,'w').write(s)
    r=subprocess.run([R+'/scripts/run-upgrade-tests.sh',old,new],capture_output=True,text=True)
    out=r.stdout+r.stderr
    failed=sorted(set(re.findall(r'^test (?!result:)(\S+)\s.*FAILED',out,re.M)))
    ok=r.returncode!=0 and 'could not compile' not in out and SAYS[name] in out
    if name.startswith(('lost-write','deleted-','written-')): ok=ok and 'changes' in failed and set(failed)<={'changes','indexes','old_data','written_again'}
    if name.startswith('no-keys'): ok=ok and failed==['written_again']
    if name.startswith('first-write'): ok=ok and failed==sorted([SAYS[name],'written_again'])
    if name.startswith('old-'): ok=ok and set(failed)-{'indexes'}=={'old_data'}
    if not ok: bad.append(name); print(r.stdout[-6000:])
    if name.startswith(('no-keys','old-','first-write')):
        i=r.stdout.find('failures:'); print('MESSAGE',name,r.stdout[i:i+700].replace('\n',' / '),flush=True)
    print('PLANT',name,'exit',r.returncode,'caught' if ok else 'NOT CAUGHT','| failed cases:',' '.join(failed),flush=True)
open(F,'w').write(clean)
for v in ('0.1.0','0.2.0','0.2.1')[PART:PART+1]:
    r=subprocess.run([R+'/scripts/run-upgrade-tests.sh',v,EDGE],capture_output=True,text=True)
    print('CLEAN',v,'exit',r.returncode,re.findall(r'(\d+ passed, \d+ known failures)',r.stdout),flush=True)
    if r.returncode: bad.append('clean '+v); print((r.stdout+r.stderr)[-6000:])
print('RESULT','ALL RIGHT' if not bad else bad); sys.exit(bool(bad))

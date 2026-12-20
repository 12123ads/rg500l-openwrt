# Never coerce whole byte counters to floating point, even for comparisons.
function decimal(s) { return s ~ /^(0|[1-9][0-9]*)$/ && length(s)<=32 }
function ge(a,b) {
	return length(a)==length(b) ? ("x" a >= "x" b) : length(a)>length(b)
}
function counter(s) { return decimal(s) && ge("18446744073709551615",s) }
function calc(a,b,sign,   i,j,c,n,out) {
	i=length(a); j=length(b)
	while (i || j || c>0) {
		n=c
		if (i) n+=substr(a,i--,1)
		if (j) n+=sign*substr(b,j--,1)
		c=int((n+10)/10)-1
		out=(n-10*c) out
	}
	sub(/^0+/, "", out)
	return length(out) ? out : "0"
}
NR==1 {
	if (NF!=(action=="restore"?2:9) || !decimal($1) || !decimal($2)) bad=1
	totalrx=$1; totaltx=$2
	prev=$3; dev=$4; index0=$5; age=$6; r=$7; t=$8; disk=$9
	next
}
{ rows[NR]=$0 }
END {
	if (bad || NR>121) exit 1
	if (action=="restore") {
		if (NR!=1) exit 1
		print totalrx,totaltx
		exit
	}
	if (action=="status") {
		if (NR<2 || now-prev>90 || now<prev) {
			print "{\"ready\":false,\"persistent\":false,\"samples\":[]}"
			exit
		}
		printf "{\"ready\":true,\"persistent\":%s,\"rx\":\"%s\",\"tx\":\"%s\",\"samples\":[",disk?"true":"false",totalrx,totaltx
		for (i=2;i<=NR;i++) printf "%s%s",i==2?"":",",rows[i]
		print "]}"
		exit
	}
	if (!NR) {
		if (saved=="") saved="0 0"
		split(saved,v," "); totalrx=v[1]; totaltx=v[2]
	}
	if (!decimal(stamp) || stamp>now || now-stamp>=60) csq=rat=""
	if (!decimal(csq) || csq>31) csq=-1
	if (!decimal(rat) || length(rat)>3) rat=""
	if (device=="-" || !decimal(idx) || !decimal(up) || !counter(rx) || !counter(tx))
		device=idx=up=rx=tx="-"
	dt=now-prev
	skew=up-age-dt
	valid=NR && dt>0 && dt<=60 && device!="-" && dev==device && idx==index0 && skew>=-1 && skew<=1 && ge(rx,r) && ge(tx,t)
	dr=dw="0"
	if (valid) {
		dr=calc(rx,r,-1); dw=calc(tx,t,-1)
		totalrx=calc(totalrx,dr,1); totaltx=calc(totaltx,dw,1)
	}
	print totalrx,totaltx,now,device,idx,up,rx,tx,persistent
	for (i=NR==121?3:2;i<=NR;i++) print rows[i]
	printf "{\"time\":%s,\"csq\":%s,\"rat\":\"%s\",\"rx\":\"%s\",\"tx\":\"%s\",\"valid\":%s}\n",wall,csq,rat,dr,dw,valid?"true":"false"
}

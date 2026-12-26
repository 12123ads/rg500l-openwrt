# Never coerce whole byte counters to floating point, even for comparisons.
function decimal(s) { return s ~ /^(0|[1-9][0-9]*)$/ && length(s)<=32 }
function bounded(s,lo,hi) { return s ~ /^-?[0-9]+$/ && s+0 >= lo && s+0 <= hi }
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
function dayok(s) {
	return s ~ /^[0-9][0-9][0-9][0-9]-[0-9][0-9]-[0-9][0-9]$/
}
function monthok(s) {
	return s ~ /^[0-9][0-9][0-9][0-9]-[0-9][0-9]$/
}
function leap(y) { return (y%4==0 && y%100!=0) || y%400==0 }
function mdays(y,m) {
	if (m==2) return leap(y) ? 29 : 28
	if (m==4 || m==6 || m==9 || m==11) return 30
	return 31
}
# Label a billing period by the month in which it starts. A configured day
# past the end of a short month starts on that month's last day.
function period(day,b,   y,m,d,last) {
	if (!dayok(day)) return "-"
	y=substr(day,1,4)+0; m=substr(day,6,2)+0; d=substr(day,9,2)+0
	if (b<1) b=1
	if (b>31) b=31
	last=mdays(y,m)
	if (b>last) b=last
	if (d>=b) return sprintf("%04d-%02d",y,m)
	m--; if (m<1) { m=12; y-- }
	return sprintf("%04d-%02d",y,m)
}
function period_start(p,b,   y,m,last) {
	if (!monthok(p)) return "-"
	y=substr(p,1,4)+0; m=substr(p,6,2)+0
	if (b<1) b=1
	if (b>31) b=31
	last=mdays(y,m)
	if (b>last) b=last
	return sprintf("%04d-%02d-%02d",y,m,b)
}
function daily_find(d,   i) {
	for (i=1;i<=ndaily;i++) if (dailyd[i]==d) return i
	return 0
}
function daily_put(d,rx,tx,   i) {
	i=daily_find(d)
	if (!i) { ndaily++; i=ndaily; dailyd[i]=d }
	dailyrx[i]=rx; dailytx[i]=tx
}
function daily_sort(   i,j,d,rx,tx) {
	for (i=2;i<=ndaily;i++) {
		d=dailyd[i]; rx=dailyrx[i]; tx=dailytx[i]
		for (j=i-1;j>=1 && dailyd[j]>d;j--) {
			dailyd[j+1]=dailyd[j]; dailyrx[j+1]=dailyrx[j]; dailytx[j+1]=dailytx[j]
		}
		dailyd[j+1]=d; dailyrx[j+1]=rx; dailytx[j+1]=tx
	}
}
function daily_trim(   i,drop) {
	if (ndaily<=31) return
	drop=ndaily-31
	for (i=drop+1;i<=ndaily;i++) {
		dailyd[i-drop]=dailyd[i]; dailyrx[i-drop]=dailyrx[i]; dailytx[i-drop]=dailytx[i]
	}
	ndaily=31
}
function daily_add(d,rx,tx,   i) {
	i=daily_find(d)
	if (i) {
		dailyrx[i]=calc(dailyrx[i],rx,1); dailytx[i]=calc(dailytx[i],tx,1)
		return
	}
	daily_put(d,rx,tx)
	daily_trim()
}
function period_sum(p,b,   i) {
	sumrx="0"; sumtx="0"
	for (i=1;i<=ndaily;i++) if (period(dailyd[i],b)==p) {
		sumrx=calc(sumrx,dailyrx[i],1); sumtx=calc(sumtx,dailytx[i],1)
	}
}
function period_from(p,b,   i,from) {
	from=""
	for (i=1;i<=ndaily;i++)
		if (period(dailyd[i],b)==p && (from=="" || dailyd[i]<from)) from=dailyd[i]
	return from
}
function load_tokens(start,   i,p,parts) {
	for (i=start;i<=NF;i++) {
		parts=split($i,p,":")
		if (parts!=3 || !dayok(p[1]) || !decimal(p[2]) || !decimal(p[3])) { bad=1; continue }
		daily_put(p[1],p[2],p[3])
	}
	daily_sort()
	daily_trim()
}
# Persistent fields: totalrx totaltx day dayrx daytx period periodrx periodtx
# followed by up to 31 day:rx:tx tokens.
function load_saved(keep_totals,   n,v,i,p,parts) {
	if (saved=="") return
	n=split(saved,v," ")
	if (n<8) { bad=1; return }
	if (!keep_totals) { totalrx=v[1]; totaltx=v[2] }
	day0=v[3]; dayrx=v[4]; daytx=v[5]
	period0=v[6]; periodrx=v[7]; periodtx=v[8]
	ndaily=0
	for (i=9;i<=n;i++) {
		parts=split(v[i],p,":")
		if (parts!=3 || !dayok(p[1]) || !decimal(p[2]) || !decimal(p[3])) { bad=1; continue }
		daily_put(p[1],p[2],p[3])
	}
	daily_sort()
	daily_trim()
}
function sync_today() {
	if (bad || day0=="-" || daily_find(day0)) return
	if (dayrx!="0" || daytx!="0") {
		daily_put(day0,dayrx,daytx)
		daily_sort(); daily_trim()
	}
}
# The last RAM row carries measured boot increments. Persistent totals and
# the on-flash format still span boots. On upgrade the original gap=0 row
# and an untrimmed ring are required to reconstruct the boot's increments.
function boot_meter(   i,f,pair) {
	bootrx=boottx=""
	if (!NR) { bootrx=boottx="0"; return }
	pair=match(rows[NR],/,"boot_rx":"[0-9]+","boot_tx":"[0-9]+"\}$/)
	if (pair) {
		split(substr(rows[NR],pair,RLENGTH),f,"\"")
		if (decimal(f[4]) && decimal(f[8])) { bootrx=f[4]; boottx=f[8] }
		return
	}
	if (action!="sample" || NR<2 || NR>=1441 || rows[2] !~ /,"gap":0[,}]/) return
	bootrx=boottx="0"
	for (i=2;i<=NR;i++) {
		pair=match(rows[i],/,"rx":"[0-9]+","tx":"[0-9]+","valid":/)
		if (!pair) { bootrx=boottx=""; return }
		split(substr(rows[i],pair,RLENGTH),f,"\"")
		if (!decimal(f[4]) || !decimal(f[8])) { bootrx=boottx=""; return }
		bootrx=calc(bootrx,f[4],1); boottx=calc(boottx,f[8],1)
	}
}
function print_saved(   i) {
	printf "%s %s %s %s %s %s %s %s", totalrx, totaltx, day0, dayrx, daytx, period0, periodrx, periodtx
	for (i=1;i<=ndaily;i++) printf " %s:%s:%s", dailyd[i], dailyrx[i], dailytx[i]
	print ""
}
NR==1 {
	if (action=="restore") {
		if (NF==2) {
			totalrx=$1; totaltx=$2
			day0="-"; dayrx="0"; daytx="0"; period0="-"; periodrx="0"; periodtx="0"
			ndaily=0
		} else if (NF>=8 && NF<=39) {
			totalrx=$1; totaltx=$2
			day0=$3; dayrx=$4; daytx=$5; period0=$6; periodrx=$7; periodtx=$8
			ndaily=0
			load_tokens(9)
		} else bad=1
	} else {
		if (NF==9) {
			totalrx=$1; totaltx=$2; prev=$3; dev=$4; index0=$5; age=$6; r=$7; t=$8; disk=$9
			day0="-"; dayrx="0"; daytx="0"; period0="-"; periodrx="0"; periodtx="0"; ndaily=0
			load_saved(1)
		} else if (NF>=15 && NF<=46) {
			totalrx=$1; totaltx=$2; prev=$3; dev=$4; index0=$5; age=$6; r=$7; t=$8; disk=$9
			day0=$10; dayrx=$11; daytx=$12; period0=$13; periodrx=$14; periodtx=$15
			ndaily=0
			load_tokens(16)
		} else bad=1
		if (!decimal(prev)) bad=1
		if (r != "-" && !decimal(r)) bad=1
		if (t != "-" && !decimal(t)) bad=1
	}
	if (!decimal(totalrx) || !decimal(totaltx)) bad=1
	if (day0 != "-" && !dayok(day0)) bad=1
	if (period0 != "-" && !monthok(period0)) bad=1
	if (!decimal(dayrx) || !decimal(daytx) || !decimal(periodrx) || !decimal(periodtx)) bad=1
	sync_today()
	# Quota reads just the atomic header, never the 12-hour sample array.
	if (action=="quota") exit
	next
}
{ rows[NR]=$0 }
END {
	if (bad) exit 1
	if (action=="quota") {
		if (NR!=1 || now<prev || now-prev>90) exit 1
		total=calc(totalrx,totaltx,1)
		if (!decimal(total) || !decimal(meter) || !decimal(amount)) exit 1
		clock=(dayok(day) && day>="2020-01-01") ? "ok" : "unset"
		if (clock=="ok" && (day<seen || (day0!="-" && day<day0))) clock="backward"
		cur=(mode=="once" ? "once" : cycle)
		fresh=(cycle=="-")
		if (mode=="monthly" && clock=="ok") {
			p=period(day,billing)
			cur=period_start(p,billing)
			if (cur!=cycle) fresh=1
		}
		gap="none"
		if (fresh) {
			if (mode=="monthly" && cur!="-") {
				period_sum(p,billing)
				used=calc(sumrx,sumtx,1)
			} else used="0"
			# A verified new monthly period expires the previous period's gap.
			# An overlapping change to the billing day is still the same exposure.
			if (newboot && !clean && cur<=seen) gap="reboot"
		} else {
			base=meter
			if (newboot) {
				# The history totals can lag the independent quota ledger by
				# six hours. Only the new boot's increments can bridge that
				# rollback. Preserve every byte already in the quota ledger.
				origin="0"
				if ((getline line < checkpoint)>0) {
					split(line,fields," ")
					if (!decimal(fields[1]) || !decimal(fields[2])) exit 1
					origin=calc(fields[1],fields[2],1)
				}
				close(checkpoint)
				if (!ge(origin,base)) { base=origin; gap="counter" }
				else if (!clean) gap="reboot"
			}
			if (!ge(total,base)) { base=total; gap="counter" }
			used=calc(amount,calc(total,base,-1),1)
		}
		if (adjust!="-") used=adjust
		if (!decimal(used)) exit 1
		over=ge(used,limit)
		printf "{\"total\":\"%s\",\"used\":\"%s\",\"remaining\":\"%s\",\"period\":\"%s\",\"clock\":\"%s\",\"gap\":\"%s\",\"over\":%s,\"warning\":%s}\n", total,used,(over?"0":calc(limit,used,-1)),cur,clock,gap,(over?"true":"false"),(warn!="0" && ge(used,warn)?"true":"false")
		exit
	}
	if (action=="restore") {
		if (NR!=1) exit 1
		print_saved()
		exit
	}
	if (action=="persist") {
		print_saved()
		exit
	}
	if (!NR) {
		totalrx="0"; totaltx="0"
		day0="-"; dayrx="0"; daytx="0"; period0="-"; periodrx="0"; periodtx="0"; ndaily=0
		if (saved!="") load_saved(0)
		if (bad) exit 1
		sync_today()
	}
	if (action=="status" || action=="summary") {
		if (NR<2 || rows[NR] !~ /\}$/ || now-prev>90 || now<prev) {
			print "{\"ready\":false,\"persistent\":false,\"samples\":[]}"
			exit
		}
		b=billing+0; if (b<1) b=1; if (b>31) b=31
		dayout=(day0=="-" ? "" : day0)
		p=(day0=="-" ? "-" : period(day0,b))
		if (p!="-") {
			period_sum(p,b)
			prx=sumrx; ptx=sumtx
			pstart=period_start(p,b)
			pfrom=period_from(p,b)
		} else { prx="0"; ptx="0"; pstart="-"; pfrom="" }
		printf "{\"ready\":true,\"persistent\":%s,\"billing\":%d,\"period\":\"%s\",\"period_rx\":\"%s\",\"period_tx\":\"%s\"", disk?"true":"false", b, (p=="-"?"":p), prx, ptx
		if (action=="status") {
			printf ",\"rx\":\"%s\",\"tx\":\"%s\",\"day\":\"%s\",\"day_rx\":\"%s\",\"day_tx\":\"%s\",\"period_start\":\"%s\",\"period_from\":\"%s\",\"daily\":[",totalrx,totaltx,dayout,dayrx,daytx,(pstart=="-"?"":pstart),pfrom
			for (i=1;i<=ndaily;i++) printf "%s{\"day\":\"%s\",\"rx\":\"%s\",\"tx\":\"%s\"}", i==1?"":",", dailyd[i], dailyrx[i], dailytx[i]
			printf "]"
		}
		boot_meter()
		if (bootrx!="") printf ",\"boot_rx\":\"%s\",\"boot_tx\":\"%s\"",bootrx,boottx
		printf ",\"samples\":["
		if (action=="status") for (i=2;i<=NR;i++) printf "%s%s", i==2?"":",", rows[i]
		print "]}"
		exit
	}
	if (action!="sample") exit 1
	if (NR>1441) exit 1
	if (!decimal(stamp) || stamp>now || now-stamp>=60) csq=rat=""
	if (!decimal(csq) || csq>31) csq=-1
	if (!decimal(rat) || length(rat)>3) rat=""
	if (device=="-" || !decimal(idx) || !decimal(up) || !counter(rx) || !counter(tx))
		device=idx=up=rx=tx="-"
	dt=now-prev
	skew=up-age-dt
	valid=NR && dt>0 && dt<=60 && device!="-" && r!="-" && t!="-" && dev==device && idx==index0 && skew>=-1 && skew<=1 && ge(rx,r) && ge(tx,t)
	extra_rx="0"; extra_tx="0"
	if (lastrx!="" && lasttx!="" && (device != dev || idx != index0) &&
	    dev != "-" && index0 != "-" && r != "-" && t != "-" &&
	    counter(lastrx) && counter(lasttx) && ge(lastrx,r) && ge(lasttx,t)) {
		extra_rx=calc(lastrx,r,-1); extra_tx=calc(lasttx,t,-1)
	}
	if (dayok(day)) {
		if (day0=="-" || day > day0) {
			day0=day; dayrx="0"; daytx="0"
		}
	}
	dr=dw="0"
	if (valid) { dr=calc(rx,r,-1); dw=calc(tx,t,-1) }
	if (extra_rx!="0" || extra_tx!="0") {
		dr=calc(dr,extra_rx,1); dw=calc(dw,extra_tx,1)
	}
	if (valid || extra_rx!="0" || extra_tx!="0") {
		totalrx=calc(totalrx,dr,1); totaltx=calc(totaltx,dw,1)
		dayrx=calc(dayrx,dr,1); daytx=calc(daytx,dw,1)
		if (day0!="-") daily_add(day0,dr,dw)
	}
	if (day0 != "-") {
		period0=period(day0,billing+0)
		period_sum(period0,billing+0)
		periodrx=sumrx; periodtx=sumtx
	} else {
		period0="-"; periodrx="0"; periodtx="0"
	}
	printf "%s %s %s %s %s %s %s %s %s %s %s %s %s %s %s", totalrx, totaltx, now, device, idx, up, rx, tx, persistent, day0, dayrx, daytx, period0, periodrx, periodtx
	for (i=1;i<=ndaily;i++) printf " %s:%s:%s", dailyd[i], dailyrx[i], dailytx[i]
	print ""
	boot_meter()
	if (NR>=2) sub(/,"boot_rx":"[0-9]+","boot_tx":"[0-9]+"\}$/,"}",rows[NR])
	for (i=NR>1440?3:2;i<=NR;i++) print rows[i]
	rowtime=decimal(wall) ? wall : 0
	rowgap=(NR && dt>0) ? dt : 0
	printf "{\"time\":%s,\"csq\":%s,\"rat\":\"%s\",\"rx\":\"%s\",\"tx\":\"%s\",\"valid\":%s,\"gap\":%s,\"cpu\":%s,\"soc_mc\":%s,\"md_5g_mc\":%s", rowtime, csq, rat, dr, dw, valid?"true":"false", rowgap, bounded(cpu,0,100)?cpu+0:"null", bounded(soc,-40000,150000)?soc+0:"null", bounded(md,-40000,150000)?md+0:"null"
	if ("RG_HISTORY_CELLS" in ENVIRON) cells=ENVIRON["RG_HISTORY_CELLS"]
	if ("RG_HISTORY_CARRIERS" in ENVIRON) carriers=ENVIRON["RG_HISTORY_CARRIERS"]
	if (cells!="" && cells ~ /^\[.*\]$/) printf ",\"cells\":%s", cells
	if (carriers!="" && carriers ~ /^\[.*\]$/) printf ",\"carriers\":%s", carriers
	if (bootrx!="") printf ",\"boot_rx\":\"%s\",\"boot_tx\":\"%s\"",calc(bootrx,dr,1),calc(boottx,dw,1)
	print "}"
}

/* Independent re-check of the payee data in SAS.
   SAS reads the raw company data, rebuilds the key results with its own code,
   and compares them with the SQL results.
   Files needed in the payee_check folder: sas_companies.csv.gz, sas_warnings.csv,
   sas_expected.csv */

options compress=yes;
%let folder = %sysget(HOME)/payee_check;
%put NOTE: Reading files from &folder;

/* 1. One standard way to write a name. Same rules as the SQL function, written again in SAS. */
%macro make_key(name, key);
    &key = upcase(basechar(&name));                                          /* capitals, no accents */
    &key = prxchange('s/&/ AND /', -1, &key);
    &key = prxchange('s/(HTTPS?:\/\/)?WWW\.|HTTPS?:\/\///', -1, &key);       /* web prefixes */
    &key = prxchange('s/\.(?=[A-Z0-9]{2})/ /', -1, &key);                    /* FIRM.COM to FIRM COM */
    &key = transtrn(&key, 'E28099'x, trimn(''));                             /* curly apostrophe */
    &key = compress(&key, '2E27'x);                                          /* dot, apostrophe */
    &key = prxchange('s/[^A-Z0-9]+/ /', -1, &key);
    &key = prxchange('s/\bLIMITED\b/LTD/', -1, &key);
    &key = prxchange('s/\bTHE\b ?//', -1, &key);
    &key = strip(&key);
%mend make_key;

/* 2. Scam warning names */
data warnings;
    length warning_id $80 name $300 key $400;
    infile "&folder/sas_warnings.csv" dsd firstobs=2 truncover lrecl=2000;
    input warning_id name;
    %make_key(name, key)
    if key ne '';
    keep warning_id key;
run;

/* 3. Read every company once. The hash table holds all scam names in memory,
      so each company is compared without sorting 5.7 million rows. */
filename comp zip "&folder/sas_companies.csv.gz" gzip;

data companies (keep=number status inc_date)
     matches   (keep=warning_id number);
    length number $20 name $300 status $80 inc_text $10 key $400 warning_id $80;
    if _n_ = 1 then do;
        declare hash scam(dataset: 'warnings', multidata: 'yes');
        scam.defineKey('key');
        scam.defineData('warning_id');
        scam.defineDone();
        call missing(warning_id);
    end;
    infile comp dsd firstobs=2 truncover lrecl=2000;
    input number name status inc_text;
    inc_date = input(inc_text, ?? ddmmyy10.);
    format inc_date yymmdd10.;
    output companies;

    %make_key(name, key)
    rc = scam.find();
    do while (rc = 0);
        output matches;
        rc = scam.find_next();
    end;
run;

/* 4. The SAS version of each result */
proc sql;
    create table checks as
    select 'company rows' as item length=80, count(*) as sas_value from companies
    union all
    select 'unique company numbers', count(distinct number) from companies
    union all
    select 'blank company numbers', sum(missing(number)) from companies
    union all
    select 'company numbers not 8 characters', sum(lengthn(number) ne 8) from companies
    union all
    select 'missing or future incorporation dates',
           sum(missing(inc_date) or inc_date > today()) from companies
    union all
    select 'warnings using a live company name', count(distinct warning_id) from matches;

    create table statuses as
    select catx(' ', 'status:', status) as item length=80, count(*) as sas_value
    from companies
    group by item;
quit;

data sas_results;
    set checks statuses;
run;

data sql_results;
    length item $80;
    infile "&folder/sas_expected.csv" dsd firstobs=2 truncover lrecl=500;
    input item sql_value;
run;

proc sort data=sas_results; by item; run;
proc sort data=sql_results; by item; run;

/* 5. Compare the two tools, line by line */
data comparison;
    merge sql_results sas_results;
    by item;
    difference = sas_value - sql_value;
    length result $12;
    if missing(sas_value) or missing(sql_value) then result = 'MISSING';
    else if difference = 0 then result = 'MATCH';
    else result = 'DIFFERENT';
    format sql_value sas_value comma12.;
run;

ods excel file="&folder/sas_check_report.xlsx" options(sheet_name='SQL against SAS');
title 'Independent re-check: SQL results against SAS results';
proc print data=comparison noobs label;
    var item sql_value sas_value difference result;
    label item='Check' sql_value='SQL' sas_value='SAS' difference='Difference' result='Result';
run;

ods excel options(sheet_name='Company status');
title 'Live companies by status';
proc freq data=companies order=freq;
    tables status / nocum;
run;

ods excel options(sheet_name='PROC COMPARE');
title 'Formal comparison';
proc compare base=sql_results compare=sas_results(rename=(sas_value=sql_value)) listall;
    id item;
run;
ods excel close;
title;

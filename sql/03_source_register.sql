UPDATE control.source_register
SET reuse_terms = 'Open Government Licence v3.0'
WHERE source_name = 'sanctions';

INSERT INTO control.source_register VALUES
('companies', 'Companies House',
 'https://download.companieshouse.gov.uk/en_output.html',
 'Monthly',
 'Free of charge. No licence stated on the download page.',
 'Company name, number, status, address, incorporation date', 35),
('fca_warnings', 'OpenSanctions (copy of the FCA Warning List)',
 'https://www.opensanctions.org/datasets/gb_fca_notices/',
 'Monthly. Last refreshed 24 Nov 2026. Newer warnings must be checked on the FCA website',
 'CC BY-NC 4.0, non-commercial use only',
 'None. The FCA website is the authority', 7);
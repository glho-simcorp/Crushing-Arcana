"""
Historical scenarios of the stress test view, as (name, first date, last
date). A scenario's return for a portfolio is its factor exposures times the
compounded factor returns of the window, so it is the part of the return that
the factors explain, with today's exposures held fixed.
"""

SCENARIOS = [
    ('COVID-19 Market Crash', '2020-02-18', '2020-03-23'),
    ('GFC Market Reversal', '2009-03-02', '2009-04-30'),
    ('European Debt Crisis 2', '2011-07-05', '2011-10-04'),
    ('Liberation Day Tariffs', '2025-04-02', '2025-04-21'),
    ('Equity Sell-Off Aug 2011', '2011-07-26', '2011-08-08'),
    ('Deepseek Monday', '2025-01-27', '2025-01-27'),
    ('Russia Ukraine War', '2022-02-24', '2022-03-07'),
    ('US Debt Ceiling Crisis', '2011-07-25', '2011-08-07'),
    ('Lehman Collapse', '2008-08-29', '2008-10-27'),
    ('Brexit Referendum', '2016-06-23', '2016-07-05'),
    ('European Debt Crisis 1', '2010-04-14', '2010-07-05'),
    ('EM Sell Off 2006', '2006-05-01', '2006-06-08'),
    ('US Equity Sell-Off Feb 2018', '2018-01-29', '2018-02-08'),
    ('US Taper Tantrum', '2013-05-22', '2013-09-11'),
    ('SVB Collapse', '2023-03-09', '2023-03-13'),
    ('Global Financial Crisis', '2007-07-18', '2007-08-16'),
    ('COVID-19 Market Recovery', '2020-03-24', '2020-05-22'),
    ('Volmageddon', '2018-01-31', '2018-03-02'),
    ('SaaSpocalypse', '2026-02-03', '2026-02-05'),
    ('US Election Rally 2016', '2016-11-08', '2017-01-20'),
    ('Momentum Crash Aug 2019', '2019-08-27', '2019-09-11'),
    ('Subprime 2007', '2007-07-09', '2007-08-16'),
    ('US Govt Shutdown 2018/19', '2018-12-22', '2019-01-25'),
    ('Bear Stearns Collapse', '2008-03-10', '2008-03-17'),
    ('China No-Sell', '2015-07-07', '2015-12-31'),
]

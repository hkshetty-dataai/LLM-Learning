from bharatstock import BharatStock
from dotenv import load_dotenv
import os
import re
import pandas as pd
from sqlalchemy import URL, create_engine, text

load_dotenv()

client = BharatStock()

url = URL.create(
    drivername="postgresql+psycopg",
    username=os.getenv("DB_USER"),
    password=os.getenv("DB_PASSWORD"),
    host=os.getenv("DB_HOST"),
    port=int(os.getenv("DB_PORT", "5432")),
    database=os.getenv("DB_NAME"),
)
engine = create_engine(url, pool_pre_ping=True)



# A single stock, with latest price + derived metrics
def get_stock_details(stock_code:str):
    """
    call this funcation to get stock details

    args : NSE stock code for a comapny

    returns: company name and stock price details
    """
    stock = client.stocks.get(stock_code)
    return stock.company_name, stock.latest_price

def price_conversion(price_in_inr:int, to_currency:str):
    """
    use this function to convert price from INR to any other currency
    
    args : price_in_inr that needs to be converted , to_currency in which price needs to be converted

    returns : converted value
    """
    rate = {"USD": 0.5, "EUR": 0.1}
    return price_in_inr * rate[to_currency]

# print(price_conversion (100, 'USD'))

def currency_conversion_rate(to_currency:str):
    """
    use this function to get currency conversion rate from INR to any other currency
    
    args :to_currency in which conversion rate is required from INR

    returns : conversion Rate
    """
    rate = {"USD": 0.5, "EUR": 0.1}
    return rate[to_currency]

def execute_query(query):
    with engine.connect() as conn:
        df = pd.read_sql(query, conn)

    return df

def get_schema(table_name):
    query = f'''
            SELECT table_name, table_schema, column_name, data_type
            FROM information_schema.columns
            WHERE table_schema='my_first_ai' and table_name = '{table_name}'
            ORDER BY ordinal_position;
        '''
    schema = execute_query(query)
    return schema


def get_list_tables():
    query = f'''
            SELECT table_name, table_schema
            FROM information_schema.tables
            WHERE table_schema='my_first_ai';
        '''
    table_list = execute_query(query)
    return table_list

# print(get_list_tables())

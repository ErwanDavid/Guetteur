import re, csv, json
import logging
import urllib.parse
import sqlite3
import hashlib
from datetime import datetime
from pathlib import Path

# ~$DB_PATH = Path(__file__).resolve().parents[2] / "exports/guetteur-20261025-221725.sqlite3"
DB_PATH = Path(__file__).resolve().parents[2] / "guetteur_live.sqlite3"

id_csv = {}
id_json = {}


logging.basicConfig(level=logging.INFO)



def get_common_ids():
    global id_csv, id_json
    common = set()
    for elem_csv in id_csv:
        if elem_csv in id_json.keys():
            logging.info(f"Common ID found: {elem_csv}") 
            common.add(elem_csv)
    return common



def load_json(file_path):
    with open(file_path, 'r', encoding='cp1252') as jsonfile:
        return json.load(jsonfile)

def import_json(file_path):
    global id_json
    js_data = load_json(file_path)
    for item in js_data:
        if 'path' in item:
            match = re.search(r'\d\d\d\d\d+', item['path'])
            if match:
                item['id'] = int(match.group())
            else:
                item['id'] = None
                logging.debug(f"No ID found for row: {item}")
            if item['id'] is not None:
                logging.debug(f"Adding JSON item with ID: {item['id']}")
                id_json[item['id']] = item
    logging.info(f"JSON - Extracted ID: {len(id_json)}")

def import_csv(file_path):
    data = []
    with open(file_path, newline='', encoding='cp1252') as csvfile:
        reader = csv.DictReader(csvfile, delimiter=';')
        for row in reader:
            data.append(row)
    logging.info(f"Imported CSV data: {len(data)}")
    return data

def csv_to_id(csv_data):
    global id_csv
    for row in csv_data:
        #logging.debug(f"Processing row: {row.keys()}")
        if 'Document pour cas' in row:
            if not row['Document pour cas']:
                logging.debug(f"No 'Document pour cas' value for row: {row}")
                continue
            #logging.debug(f"Processing cas for row: {row}")
            match = re.search(r'\d\d\d\d\d+', row['Document pour cas'])
            if match:
                row['id'] = int(match.group())
            else:
                row['id'] = None
                logging.debug(f"No ID found for row: {row['Document pour cas']}")
            
            if row['id'] is not None:
                id_csv[row['id']] = row
                logging.debug(f"Added row to ID CSV mapping: {row}")
    logging.info(f"CSV - Extracted ID: {len(id_csv)}")

def insert_into_sql(data):
    content_text = data['content_text']
    row = {
        'id': data['id'],
        'source_id': data['source_id'],
        'url': data['url'],
        'title': data['title'],
        'author': data.get('author') or None,
        'kind': data.get('kind', 'pdf'),
        'published_at': data.get('published_at'),
        'fetched_at': datetime.now().isoformat(sep=' '),
        'content_text': content_text,
        'content_hash': hashlib.sha256(content_text.encode('utf-8')).hexdigest(),
        'tags': json.dumps(data.get('tags', [])),
        'summary_status': data.get('summary_status', 'pending'),
        'summary_attempts': 0,
        'extract_status': data.get('extract_status', 'pending'),
        'extract_attempts': 0,
    }
    cols = ", ".join(row)
    placeholders = ", ".join(f":{k}" for k in row)
    with sqlite3.connect(DB_PATH, timeout=60) as conn:
        # UNIQUE (url, content_hash): re-runs skip existing rows
        cur = conn.execute(f"INSERT OR IGNORE INTO document ({cols}) VALUES ({placeholders})", row)
    #logging.info(f"Inserted into SQL: {cur.rowcount} row(s) for {row['url']}")


# main
if __name__ == "__main__":
    min_id = 600
    csv_data = import_csv("geipan_pdf/data/export_cas.csv")
    csv_to_id(csv_data)
    logging.info(f"ID CSV mapping: {len(id_csv)}")
    import_json("geipan_pdf/data/output_SUM_geipan.json")
    logging.info(f"ID JSON mapping: {len(id_json)}")
    common_ids = get_common_ids()
    logging.info(f"Common IDs: {len(common_ids)}")
    for com_id in common_ids:
        insert_data = {}
        min_id = min_id+1
        insert_data['id'] = min_id
        insert_data['source_id'] = "geipan importer"
        insert_data['url'] = id_json[com_id]['path'].replace("\\", "/").replace("/net/DATASET/geipan/", "www.")
        insert_data['url'] = "http://" +  urllib.parse.quote(insert_data['url'], safe='/', encoding=None, errors=None)
        insert_data['author'] = id_json[com_id].get('author', "")
        #insert_data['kind'] = ""
        insert_data['title'] = id_csv[com_id]['Titre du Cas']
        insert_data['content_text'] =  id_json[com_id].get('Summary', "") + str(id_csv[com_id])
        #logging.info(f"Common ID: {com_id}")
        #logging.info(f"CSV Data: {id_csv[com_id]}")
        #logging.info(f"JSON Data: {id_json[com_id]}")
        logging.info(f"Insert Data: {insert_data}")
        insert_into_sql(insert_data)
    
    #print(id_csv.keys())
    #print(id_json.keys())
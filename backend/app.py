"""
Flask API for Data Insights Explorer
Provides REST endpoints for all data operations
"""

from flask import Flask, request, jsonify, session, send_from_directory
from werkzeug.exceptions import HTTPException
import pandas as pd
import io
import sys
import os
import math
import secrets
import threading
import time

# Add parent directory to path
sys.path.insert(0, os.path.dirname(__file__))

from data_structures.dynamic_array import DynamicArray
from data_structures.hash_table import HashTable
from data_structures.bst import BinarySearchTree
from data_structures.avl_tree import AVLTree
from data_structures.graph import Graph
from algorithms.sorting import SortingAlgorithms
from algorithms.searching import SearchingAlgorithms
from utils.statistics import Statistics
from utils.query_engine import QueryEngine
from utils.sample_data import SampleDataGenerator

BASE_DIR = os.path.dirname(os.path.abspath(__file__))
FRONTEND_DIST = os.path.abspath(os.path.join(BASE_DIR, '..', 'frontend', 'dist'))
APP_ENV = os.getenv('APP_ENV', 'development').lower()
secret_key = os.getenv('SECRET_KEY')
if APP_ENV == 'production' and not secret_key:
    raise RuntimeError('SECRET_KEY must be configured in production')

app = Flask(__name__, static_folder=None)
app.config.update(
    SECRET_KEY=secret_key or secrets.token_hex(32),
    MAX_CONTENT_LENGTH=5 * 1024 * 1024,
    SESSION_COOKIE_HTTPONLY=True,
    SESSION_COOKIE_SAMESITE='Lax',
    SESSION_COOKIE_SECURE=APP_ENV == 'production',
    PERMANENT_SESSION_LIFETIME=7200,
)

WORKSPACE_TTL_SECONDS = 7200
MAX_WORKSPACES = 20
workspaces = {}
workspaces_lock = threading.Lock()


def get_workspace_state():
    """Return an isolated, short-lived workspace for this browser session."""
    workspace_id = session.get('workspace_id')
    if not workspace_id:
        workspace_id = secrets.token_urlsafe(32)
        session['workspace_id'] = workspace_id
    session.permanent = True

    now = time.time()
    with workspaces_lock:
        expired = [
            key for key, workspace in workspaces.items()
            if now - workspace['last_seen'] > WORKSPACE_TTL_SECONDS
        ]
        for key in expired:
            del workspaces[key]

        workspace = workspaces.get(workspace_id)
        if workspace is None:
            if len(workspaces) >= MAX_WORKSPACES:
                oldest = min(workspaces, key=lambda key: workspaces[key]['last_seen'])
                del workspaces[oldest]
            workspace = {
                'data': [],
                'structures': {'array': None, 'hash': None, 'bst': None, 'avl': None, 'graph': None},
                'last_seen': now,
            }
            workspaces[workspace_id] = workspace
        workspace['last_seen'] = now
        return workspace


@app.errorhandler(413)
def upload_too_large(_error):
    return jsonify({'error': 'Upload exceeds the 5 MB limit'}), 413


@app.errorhandler(Exception)
def handle_unexpected_error(error):
    if isinstance(error, HTTPException):
        return jsonify({'error': error.description}), error.code
    app.logger.exception('Unhandled request error', exc_info=error)
    return jsonify({'error': 'An unexpected server error occurred'}), 500


def handle_request_error(error):
    if error.code == 413:
        return upload_too_large(error)
    return jsonify({'error': error.description}), error.code


@app.route('/', defaults={'path': ''})
@app.route('/<path:path>')
def serve_frontend(path):
    if path == 'api' or path.startswith('api/'):
        return jsonify({'error': 'Not found'}), 404
    if not os.path.isdir(FRONTEND_DIST):
        return jsonify({'error': 'Frontend build is not available'}), 404
    if path and os.path.isfile(os.path.join(FRONTEND_DIST, path)):
        return send_from_directory(FRONTEND_DIST, path)
    return send_from_directory(FRONTEND_DIST, 'index.html')

@app.route('/api/health', methods=['GET'])
def health_check():
    """Health check endpoint"""
    return jsonify({'status': 'ok', 'message': 'Data Insights Explorer API is running'})

@app.route('/api/upload', methods=['POST'])
def upload_csv():
    """Upload and parse CSV file"""
    state = get_workspace_state()
    
    try:
        if 'file' not in request.files:
            return jsonify({'error': 'No file provided'}), 400
        
        file = request.files['file']
        
        if file.filename == '':
            return jsonify({'error': 'No file selected'}), 400
        
        # Read file bytes
        raw_bytes = file.read()
        
        # Try multiple encodings
        content = None
        for encoding in ['utf-8', 'utf-8-sig', 'latin-1', 'cp1252', 'iso-8859-1']:
            try:
                content = raw_bytes.decode(encoding)
                break
            except (UnicodeDecodeError, ValueError):
                continue
        
        if content is None:
            return jsonify({'error': 'Could not decode file. Please save as UTF-8.'}), 400
        
        # Try common delimiters
        df = None
        for sep in [',', ';', '\t', '|']:
            try:
                test_df = pd.read_csv(io.StringIO(content), sep=sep, nrows=5001)
                if len(test_df.columns) > 1:
                    df = test_df
                    break
            except Exception:
                continue
        
        # Fallback: default comma
        if df is None:
            df = pd.read_csv(io.StringIO(content), nrows=5001)
        
        if df.empty:
            return jsonify({'error': 'CSV file is empty or has no valid data'}), 400
        
        # Replace NaN/inf with None for JSON serialization
        df = df.where(pd.notnull(df), None)
        df = df.replace([float('inf'), float('-inf')], None)
        
        # Convert to list of dicts
        if len(df) > 5000 or len(df.columns) > 50:
            return jsonify({'error': 'CSV exceeds the limit of 5,000 rows or 50 columns'}), 400

        state['data'] = df.to_dict('records')
        state['structures'] = {'array': None, 'hash': None, 'bst': None, 'avl': None, 'graph': None}
        
        # Clean up any remaining NaN values in the records
        for record in state['data']:
            for key, value in record.items():
                if isinstance(value, float) and (pd.isna(value) or not math.isfinite(value)):
                    record[key] = None
        
        # Get column info
        columns = list(df.columns)
        dtypes = {col: str(df[col].dtype) for col in columns}
        
        return jsonify({
            'success': True,
            'data': state['data'],
            'columns': columns,
            'dtypes': dtypes,
            'count': len(state['data'])
        })
    
    except pd.errors.EmptyDataError:
        return jsonify({'error': 'CSV file is empty'}), 400
    except pd.errors.ParserError as e:
        return jsonify({'error': f'Could not parse CSV: {str(e)}'}), 400
    except HTTPException as error:
        return handle_request_error(error)
    except Exception:
        app.logger.exception('Request failed')
        return jsonify({'error': 'Unable to process this request'}), 500

@app.route('/api/sample/<dataset_type>', methods=['GET'])
def load_sample(dataset_type):
    """Load sample dataset"""
    state = get_workspace_state()
    
    try:
        if dataset_type == 'students':
            state['data'] = SampleDataGenerator.generate_students(50)
        elif dataset_type == 'sales':
            state['data'] = SampleDataGenerator.generate_sales(50)
        elif dataset_type == 'sensors':
            state['data'] = SampleDataGenerator.generate_sensors(50)
        else:
            return jsonify({'error': 'Invalid dataset type'}), 400
        
        state['structures'] = {'array': None, 'hash': None, 'bst': None, 'avl': None, 'graph': None}
        columns = list(state['data'][0].keys()) if state['data'] else []
        
        return jsonify({
            'success': True,
            'data': state['data'],
            'columns': columns,
            'count': len(state['data'])
        })
    
    except Exception:
        app.logger.exception('Request failed')
        return jsonify({'error': 'Unable to process this request'}), 500

@app.route('/api/structure/<structure_type>', methods=['POST'])
def build_structure(structure_type):
    """Build and visualize data structure"""
    state = get_workspace_state()
    
    try:
        key_field = (request.get_json(silent=True) or {}).get('keyField')
        
        if structure_type == 'array':
            array = DynamicArray()
            array.from_list(state['data'])
            state['structures']['array'] = array
            return jsonify(array.get_visualization_data())
        
        elif structure_type == 'hash':
            hash_table = HashTable()
            hash_table.from_dict_list(state['data'], key_field)
            state['structures']['hash'] = hash_table
            return jsonify(hash_table.get_visualization_data())
        
        elif structure_type == 'bst':
            bst = BinarySearchTree()
            bst.from_dict_list(state['data'], key_field)
            state['structures']['bst'] = bst
            return jsonify(bst.get_visualization_data())
        
        elif structure_type == 'avl':
            avl = AVLTree()
            avl.from_dict_list(state['data'], key_field)
            state['structures']['avl'] = avl
            return jsonify(avl.get_visualization_data())
        
        else:
            return jsonify({'error': 'Invalid structure type'}), 400
    
    except Exception:
        app.logger.exception('Request failed')
        return jsonify({'error': 'Unable to process this request'}), 500

@app.route('/api/sort', methods=['POST'])
def sort_data():
    """Sort data using specified algorithm"""
    state = get_workspace_state()
    
    try:
        algorithm = (request.get_json(silent=True) or {}).get('algorithm')
        field = (request.get_json(silent=True) or {}).get('field')
        
        if algorithm == 'bubble':
            result = SortingAlgorithms.bubble_sort(state['data'], field)
        elif algorithm == 'merge':
            result = SortingAlgorithms.merge_sort(state['data'], field)
        elif algorithm == 'quick':
            result = SortingAlgorithms.quick_sort(state['data'], field)
        elif algorithm == 'heap':
            result = SortingAlgorithms.heap_sort(state['data'], field)
        else:
            return jsonify({'error': 'Invalid algorithm'}), 400
        
        return jsonify(result)
    
    except Exception:
        app.logger.exception('Request failed')
        return jsonify({'error': 'Unable to process this request'}), 500

@app.route('/api/search', methods=['POST'])
def search_data():
    """Search data using specified algorithm"""
    state = get_workspace_state()
    
    try:
        algorithm = (request.get_json(silent=True) or {}).get('algorithm')
        target = (request.get_json(silent=True) or {}).get('target')
        field = (request.get_json(silent=True) or {}).get('field')
        
        if algorithm == 'linear':
            result = SearchingAlgorithms.linear_search(state['data'], target, field)
        elif algorithm == 'binary':
            # Sort data first for binary search
            sorted_data = sorted(state['data'], key=lambda x: x.get(field, 0))
            result = SearchingAlgorithms.binary_search(sorted_data, target, field)
        elif algorithm == 'hash':
            if state['structures']['hash'] is None:
                return jsonify({'error': 'Hash table not built'}), 400
            result = SearchingAlgorithms.hash_search(state['structures']['hash'], target)
        else:
            return jsonify({'error': 'Invalid algorithm'}), 400
        
        return jsonify(result)
    
    except Exception:
        app.logger.exception('Request failed')
        return jsonify({'error': 'Unable to process this request'}), 500

@app.route('/api/search/compare', methods=['POST'])
def compare_searches():
    """Compare all search algorithms"""
    state = get_workspace_state()
    
    try:
        target = (request.get_json(silent=True) or {}).get('target')
        field = (request.get_json(silent=True) or {}).get('field')
        
        # Build hash table if not exists
        if state['structures']['hash'] is None and field:
            hash_table = HashTable()
            hash_table.from_dict_list(state['data'], field)
            state['structures']['hash'] = hash_table
        
        result = SearchingAlgorithms.compare_all(
            state['data'],
            target,
            field,
            state['structures']['hash']
        )
        
        return jsonify(result)
    
    except Exception:
        app.logger.exception('Request failed')
        return jsonify({'error': 'Unable to process this request'}), 500

@app.route('/api/graph/build', methods=['POST'])
def build_graph():
    """Build similarity graph"""
    state = get_workspace_state()
    
    try:
        field = (request.get_json(silent=True) or {}).get('field')
        threshold = (request.get_json(silent=True) or {}).get('threshold', 0.7)
        
        graph = Graph.build_similarity_graph(state['data'], field, threshold)
        state['structures']['graph'] = graph
        
        return jsonify(graph.get_visualization_data())
    
    except Exception:
        app.logger.exception('Request failed')
        return jsonify({'error': 'Unable to process this request'}), 500

@app.route('/api/graph/traverse', methods=['POST'])
def traverse_graph():
    """Traverse graph using BFS or DFS"""
    state = get_workspace_state()
    
    try:
        algorithm = (request.get_json(silent=True) or {}).get('algorithm')
        start_node = (request.get_json(silent=True) or {}).get('startNode', 0)
        
        if state['structures']['graph'] is None:
            return jsonify({'error': 'Graph not built'}), 400
        
        graph = state['structures']['graph']
        
        if algorithm == 'bfs':
            result = graph.bfs(start_node)
        elif algorithm == 'dfs':
            result = graph.dfs(start_node)
        else:
            return jsonify({'error': 'Invalid algorithm'}), 400
        
        return jsonify(result)
    
    except Exception:
        app.logger.exception('Request failed')
        return jsonify({'error': 'Unable to process this request'}), 500

@app.route('/api/statistics', methods=['POST'])
def compute_statistics():
    """Compute statistical analysis"""
    state = get_workspace_state()
    
    try:
        field = (request.get_json(silent=True) or {}).get('field')
        
        result = Statistics.summary(state['data'], field)
        
        return jsonify(result)
    
    except Exception:
        app.logger.exception('Request failed')
        return jsonify({'error': 'Unable to process this request'}), 500

@app.route('/api/query', methods=['POST'])
def execute_query():
    """Execute query on data"""
    state = get_workspace_state()
    
    try:
        query_string = (request.get_json(silent=True) or {}).get('query')
        field = (request.get_json(silent=True) or {}).get('field')
        
        result = QueryEngine.execute_query(state['data'], query_string, field)
        
        return jsonify({
            'success': True,
            'result': result,
            'count': len(result) if isinstance(result, list) else None
        })
    
    except Exception:
        app.logger.exception('Request failed')
        return jsonify({'error': 'Unable to process this request'}), 500

@app.route('/api/data', methods=['GET'])
def get_current_data():
    """Get current dataset"""
    state = get_workspace_state()
    
    return jsonify({
        'data': state['data'],
        'count': len(state['data'])
    })

if __name__ == '__main__':
    # Generate sample data on startup
    print("Generating sample datasets...")
    os.makedirs('data', exist_ok=True)
    SampleDataGenerator.generate_all_samples('data')
    print("Sample datasets created in ./data/")
    
    print("Starting Flask server...")
    app.run(host='0.0.0.0', port=int(os.getenv('PORT', '5000')), debug=False)

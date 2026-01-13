#!/usr/bin/env python3
"""
Robot Framework to Grafana Integration Script
Fetches test execution data from Robot Framework JSON output and provides API endpoints for Grafana dashboards
"""

import os
import json
from datetime import datetime, timedelta
from flask import Flask, jsonify, request
from collections import defaultdict

app = Flask(__name__)

# Configuration
ROBOT_REPORT_FILE = "/home/ubuntu/grafana/output.json"  # JSON file path
PORT = 5000
CACHE_FILE = "/tmp/robot_cache.json"  # Use /tmp for cache (writable by all users)
CACHE_TTL = 300  # 5 minutes cache

def parse_robot_json(json_file):
    """Parse Robot Framework JSON report and extract comprehensive data"""
    try:
        with open(json_file, 'r') as f:
            data = json.load(f)

        robot_data = data.get('robot', {})
        suite = robot_data.get('suite', {})

        if not suite:
            return None

        suite_data = {
            "name": suite.get('@name', 'Unknown Suite'),
            "source": suite.get('@source', 'Unknown Source'),
            "id": suite.get('@id', 'unknown'),
            "generator": robot_data.get('@generator', 'Unknown'),
            "generated": robot_data.get('@generated', datetime.now().isoformat()),
            "timestamp": datetime.now().isoformat(),
            "metrics": {
                "total_tests": 0,
                "passed": 0,
                "failed": 0,
                "skipped": 0,
                "execution_time": 0.0,
                "test_steps": 0,
                "keywords_executed": 0
            },
            "test_cases": [],
            "clients": [],
            "keywords": defaultdict(lambda: {"count": 0, "passed": 0, "failed": 0, "total_time": 0.0}),
            "variables": defaultdict(list),
            "performance": {
                "fastest_step": float('inf'),
                "slowest_step": 0.0,
                "avg_step_duration": 0.0
            }
        }

        # Process test cases
        tests = suite.get('test', [])
        if not isinstance(tests, list):
            tests = [tests]

        for test in tests:
            test_case = process_test_case(test, suite_data["clients"], suite_data["name"])
            if test_case:
                suite_data["test_cases"].append(test_case)

                # Update suite metrics
                suite_data["metrics"]["total_tests"] += 1
                suite_data["metrics"]["execution_time"] += test_case["duration"]
                suite_data["metrics"]["test_steps"] += test_case["step_count"]

                if test_case["status"] == "PASS":
                    suite_data["metrics"]["passed"] += 1
                elif test_case["status"] == "FAIL":
                    suite_data["metrics"]["failed"] += 1
                elif test_case["status"] == "SKIP":
                    suite_data["metrics"]["skipped"] += 1

                # Update performance metrics
                for step in test_case["steps"]:
                    step_duration = step["duration"]
                    if step_duration > 0:
                        suite_data["performance"]["fastest_step"] = min(suite_data["performance"]["fastest_step"], step_duration)
                        suite_data["performance"]["slowest_step"] = max(suite_data["performance"]["slowest_step"], step_duration)
                    suite_data["metrics"]["keywords_executed"] += 1

        # Calculate averages
        if suite_data["metrics"]["test_steps"] > 0:
            suite_data["performance"]["avg_step_duration"] = suite_data["metrics"]["execution_time"] / suite_data["metrics"]["test_steps"]

        # Fix infinite value
        if suite_data["performance"]["fastest_step"] == float('inf'):
            suite_data["performance"]["fastest_step"] = 0.0

        return suite_data

    except Exception as e:
        print(f"Error parsing {json_file}: {e}")
        import traceback
        traceback.print_exc()
        return None

def process_test_case(test_data, clients_list, suite_name):
    """Process individual test case and extract detailed information"""
    test_name = test_data.get('@name', 'Unknown Test')
    test_id = test_data.get('@id', 'unknown')
    test_line = test_data.get('@line', '')

    # Get test status from the test's status field
    status_data = test_data.get('status', {})
    test_status = status_data.get('@status', 'UNKNOWN')
    start_time = status_data.get('@start', '')

    try:
        duration = float(status_data.get('@elapsed', 0))
    except (ValueError, TypeError):
        duration = 0.0

    test_case = {
        "id": test_id,
        "name": test_name,
        "line": test_line,
        "status": test_status,
        "start_time": start_time,
        "end_time": datetime.now().isoformat(),
        "duration": duration,
        "step_count": 0,
        "steps": [],
        "variables_set": set(),
        "keywords_used": set()
    }

    # Process keywords and for loops in the test
    items = test_data.get('kw', [])
    if not isinstance(items, list):
        items = [items]

    fors = test_data.get('for', [])
    if not isinstance(fors, list):
        fors = [fors]
    items.extend(fors)

    for item in items:
        if '@name' in item:  # It's a keyword
            step = process_keyword(item, 0, clients_list, test_name, suite_name)
            if step:
                test_case["steps"].append(step)
                test_case["step_count"] += 1
                if step.get("variables"):
                    test_case["variables_set"].update(step["variables"])
                if step.get("keyword_name"):
                    test_case["keywords_used"].add(step["keyword_name"])
        elif '@flavor' in item:  # It's a for loop
            iterations = item.get('iter', [])
            if not isinstance(iterations, list):
                iterations = [iterations]

            for iteration in iterations:
                iteration_kws = iteration.get('kw', [])
                if not isinstance(iteration_kws, list):
                    iteration_kws = [iteration_kws]

                client_name = "Unknown"
                for kw in iteration_kws:
                    if kw.get('@name') == 'Log':
                        msg = kw.get('msg', {})
                        if isinstance(msg, dict):
                            text = msg.get('#text', '')
                            if text.startswith('Running client:'):
                                client_name = text.split(':', 1)[1].strip()
                                break

                iter_status_data = iteration.get('status', {})
                iter_status = iter_status_data.get('@status', 'UNKNOWN')

                clients_list.append({
                    "name": client_name,
                    "status": iter_status,
                    "test_case": test_name,
                    "suite": suite_name
                })

                for kw in iteration_kws:
                    step = process_keyword(kw, 0, clients_list, test_name, suite_name)
                    if step:
                        test_case["steps"].append(step)
                        test_case["step_count"] += 1
                        if step.get("variables"):
                            test_case["variables_set"].update(step["variables"])
                        if step.get("keyword_name"):
                            test_case["keywords_used"].add(step["keyword_name"])

    # Convert sets to lists for JSON serialization
    test_case["variables_set"] = list(test_case["variables_set"])
    test_case["keywords_used"] = list(test_case["keywords_used"])

    return test_case

def process_keyword(kw_data, depth=0, clients_list=None, test_name=None, suite_name=None):
    """Process individual keyword execution recursively"""
    step = {
        "keyword_name": kw_data.get('@name', 'Unknown'),
        "keyword_owner": kw_data.get('@owner', 'Unknown'),
        "keyword_library": kw_data.get('@owner', 'Unknown'),
        "status": "UNKNOWN",
        "start_time": "",
        "duration": 0.0,
        "message": "",
        "variables": [],
        "arguments": [],
        "keywords": [],
        "documentation": kw_data.get('@doc', '')
    }

    # Get status information
    status_data = kw_data.get('status', {})
    if status_data:
        step["status"] = status_data.get('@status', 'UNKNOWN')
        step["start_time"] = status_data.get('@start', '')
        try:
            step["duration"] = float(status_data.get('@elapsed', 0))
        except (ValueError, TypeError):
            step["duration"] = 0.0

    # Get message/log
    msg_data = kw_data.get('msg', {})
    if msg_data:
        if isinstance(msg_data, list):
            step["message"] = ' | '.join([m.get('#text', '') for m in msg_data if m.get('#text')])
        else:
            step["message"] = msg_data.get('#text', '')

    # Get variable if set
    var = kw_data.get('var')
    if var:
        step["variables"].append(var)

    # Get arguments
    args = kw_data.get('arg', [])
    if not isinstance(args, list):
        args = [args]
    for arg in args:
        if arg:
            step["arguments"].append(str(arg))

    # Process nested keywords and for loops recursively (but limit depth to avoid too deep recursion)
    if depth < 5:
        items = kw_data.get('kw', [])
        if not isinstance(items, list):
            items = [items]

        fors = kw_data.get('for', [])
        if not isinstance(fors, list):
            fors = [fors]
        items.extend(fors)

        for item in items:
            if '@name' in item: # It's a keyword
                nested_step = process_keyword(item, depth + 1, clients_list, test_name, suite_name)
                if nested_step:
                    step["keywords"].append(nested_step)
            elif '@flavor' in item: # It's a for loop
                iterations = item.get('iter', [])
                if not isinstance(iterations, list):
                    iterations = [iterations]

                for iteration in iterations:
                    iteration_kws = iteration.get('kw', [])
                    if not isinstance(iteration_kws, list):
                        iteration_kws = [iteration_kws]

                    client_name = "Unknown"
                    for kw in iteration_kws:
                        if kw.get('@name') == 'Log':
                            msg = kw.get('msg', {})
                            if isinstance(msg, dict):
                                text = msg.get('#text', '')
                                if text.startswith('Running client:'):
                                    client_name = text.split(':', 1)[1].strip()
                                    break

                    iter_status_data = iteration.get('status', {})
                    iter_status = iter_status_data.get('@status', 'UNKNOWN')

                    if clients_list is not None:
                        clients_list.append({
                            "name": client_name,
                            "status": iter_status,
                            "test_case": test_name,
                            "suite": suite_name
                        })

                    for kw in iteration_kws:
                        nested_step = process_keyword(kw, depth + 1, clients_list, test_name, suite_name)
                        if nested_step:
                            step["keywords"].append(nested_step)

    return step

def load_cached_data():
    """Load cached data if available and not expired"""
    try:
        if os.path.exists(CACHE_FILE):
            with open(CACHE_FILE, 'r') as f:
                cache_data = json.load(f)
                cache_time = datetime.fromisoformat(cache_data.get('timestamp', ''))

                if datetime.now() - cache_time < timedelta(seconds=CACHE_TTL):
                    print(f"Using cached data from {cache_time}")
                    return cache_data.get('data', [])
    except Exception as e:
        print(f"Error loading cache: {e}")

    return None

def save_cached_data(data):
    """Save data to cache"""
    try:
        cache_data = {
            'timestamp': datetime.now().isoformat(),
            'data': data
        }
        with open(CACHE_FILE, 'w') as f:
            json.dump(cache_data, f, indent=2)
        print(f"Cache saved at {datetime.now()}")
    except Exception as e:
        print(f"Error saving cache: {e}")

def get_all_robot_data(force_refresh=False):
    """Get all Robot Framework test data"""
    # Try to use cached data if available
    if not force_refresh:
        cached_data = load_cached_data()
        if cached_data:
            return cached_data

    all_data = []

    # Process single JSON file
    if os.path.exists(ROBOT_REPORT_FILE):
        print(f"Processing: {ROBOT_REPORT_FILE}")
        suite_data = parse_robot_json(ROBOT_REPORT_FILE)
        if suite_data:
            all_data.append(suite_data)
        else:
            print("Failed to parse Robot Framework JSON file")
    else:
        print(f"Warning: Report file not found: {ROBOT_REPORT_FILE}")

    # Save to cache
    save_cached_data(all_data)

    return all_data

@app.route('/api/robot/suites', methods=['GET'])
def get_suites():
    """Get list of all test suites"""
    data = get_all_robot_data()

    suites = [{
        "name": suite["name"],
        "id": suite["id"],
        "source": suite["source"],
        "timestamp": suite["timestamp"],
        "metrics": suite["metrics"]
    } for suite in data]

    return jsonify({
        "status": "success",
        "count": len(suites),
        "data": suites
    })

@app.route('/api/robot/suite/<suite_id>', methods=['GET'])
def get_suite_details(suite_id):
    """Get detailed information for a specific suite"""
    data = get_all_robot_data()

    for suite in data:
        if suite["id"] == suite_id:
            return jsonify({
                "status": "success",
                "data": suite
            })

    return jsonify({"error": f"Suite {suite_id} not found"}), 404

@app.route('/api/robot/metrics', methods=['GET'])
def get_metrics():
    """Get aggregated metrics with filtering options"""
    # Get filter parameters
    status_filter = request.args.get('status', '').lower()
    min_duration = request.args.get('min_duration', type=float, default=0)
    max_duration = request.args.get('max_duration', type=float, default=float('inf'))

    data = get_all_robot_data()

    # Apply filters
    filtered_data = []
    for suite in data:
        filtered_suite = {
            "name": suite["name"],
            "id": suite["id"],
            "metrics": suite["metrics"].copy(),
            "test_cases": []
        }

        # Filter test cases
        for test_case in suite["test_cases"]:
            # Apply status filter
            if status_filter and status_filter != 'all' and test_case["status"].lower() != status_filter:
                continue

            # Apply duration filter
            if not (min_duration <= test_case["duration"] <= max_duration):
                continue

            filtered_suite["test_cases"].append({
                "id": test_case["id"],
                "name": test_case["name"],
                "status": test_case["status"],
                "duration": test_case["duration"],
                "step_count": test_case["step_count"]
            })

        # Only include suites with matching test cases
        if filtered_suite["test_cases"]:
            filtered_data.append(filtered_suite)

    return jsonify({
        "status": "success",
        "count": len(filtered_data),
        "filters": {
            "status": status_filter,
            "min_duration": min_duration,
            "max_duration": max_duration
        },
        "data": filtered_data
    })

@app.route('/api/robot/test/summary', methods=['GET'])
def get_test_summary():
    """Get test case summary with overall status"""
    data = get_all_robot_data()

    test_summaries = []

    for suite in data:
        for test_case in suite["test_cases"]:
            # Count keyword statuses
            total_keywords = 0
            passed_keywords = 0
            failed_keywords = 0

            def count_keywords_recursive(kw):
                nonlocal total_keywords, passed_keywords, failed_keywords
                total_keywords += 1
                if kw.get("status") == "PASS":
                    passed_keywords += 1
                elif kw.get("status") == "FAIL":
                    failed_keywords += 1

                # Process nested keywords
                for nested_kw in kw.get("keywords", []):
                    count_keywords_recursive(nested_kw)

            # Count all keywords in the test
            for step in test_case["steps"]:
                count_keywords_recursive(step)

            test_summary = {
                "test_id": test_case["id"],
                "test_name": test_case["name"],
                "suite_name": suite["name"],
                "suite_id": suite["id"],
                "overall_status": test_case["status"],
                "duration": test_case["duration"],
                "start_time": test_case["start_time"],
                "total_keywords": total_keywords,
                "passed_keywords": passed_keywords,
                "failed_keywords": failed_keywords,
                "keyword_pass_rate": (passed_keywords / total_keywords * 100) if total_keywords > 0 else 0
            }

            test_summaries.append(test_summary)

    return jsonify({
        "status": "success",
        "count": len(test_summaries),
        "data": test_summaries
    })

@app.route('/api/robot/test/details', methods=['GET'])
def get_test_details_hierarchical():
    """Get hierarchical test data with keywords grouped under each test"""
    data = get_all_robot_data()

    def extract_all_keywords_flat(kw, depth=0):
        """Recursively flatten all keywords including nested ones"""
        keywords_list = []

        keyword_info = {
            "name": kw.get("keyword_name", "Unknown"),
            "owner": kw.get("keyword_owner", "Unknown"),
            "status": kw.get("status", "UNKNOWN"),
            "duration": kw.get("duration", 0.0),
            "start_time": kw.get("start_time", ""),
            "message": kw.get("message", ""),
            "depth": depth
        }
        keywords_list.append(keyword_info)

        # Process nested keywords
        for nested_kw in kw.get("keywords", []):
            nested_keywords = extract_all_keywords_flat(nested_kw, depth + 1)
            keywords_list.extend(nested_keywords)

        return keywords_list

    all_test_details = []

    for suite in data:
        for test_case in suite["test_cases"]:
            # Extract all keywords for this test
            all_keywords = []
            for step in test_case["steps"]:
                keywords = extract_all_keywords_flat(step)
                all_keywords.extend(keywords)

            # Calculate overall status based on keywords
            failed_keywords = [kw for kw in all_keywords if kw["status"] == "FAIL"]
            overall_status = "FAIL" if len(failed_keywords) > 0 else "PASS"
            failed_steps = ", ".join([kw["name"] for kw in failed_keywords]) if failed_keywords else "None"

            # Add each keyword as a separate row with test context
            for idx, keyword in enumerate(all_keywords):
                row = {
                    "row_type": "KEYWORD",
                    "test_id": test_case["id"],
                    "test_name": test_case["name"],
                    "test_status": "",
                    "test_duration": "",
                    "keyword_name": keyword["name"],
                    "keyword_owner": keyword["owner"],
                    "keyword_status": keyword["status"],
                    "keyword_duration": keyword["duration"],
                    "keyword_start_time": keyword["start_time"],
                    "keyword_message": keyword["message"],
                    "keyword_depth": keyword["depth"],
                    "failed_steps": "",
                    "suite_name": suite["name"]
                }
                all_test_details.append(row)

            # Add summary row after all keywords
            summary_row = {
                "row_type": "SUMMARY",
                "test_id": test_case["id"],
                "test_name": test_case["name"],
                "test_status": overall_status,
                "test_duration": test_case["duration"],
                "keyword_name": f"══════ TEST SUMMARY: {test_case['id']} ══════",
                "keyword_owner": "",
                "keyword_status": overall_status,
                "keyword_duration": "",
                "keyword_start_time": "",
                "keyword_message": f"Total Keywords: {len(all_keywords)} | Passed: {len([k for k in all_keywords if k['status']=='PASS'])} | Failed: {len(failed_keywords)}",
                "keyword_depth": 0,
                "failed_steps": failed_steps,
                "suite_name": suite["name"]
            }
            all_test_details.append(summary_row)

    return jsonify({
        "status": "success",
        "count": len(all_test_details),
        "data": all_test_details
    })

@app.route('/api/robot/test/grouped', methods=['GET'])
def get_test_grouped():
    """Get test data grouped with summary - optimized for Grafana table view"""
    data = get_all_robot_data()

    def extract_all_keywords_flat(kw, depth=0, row_num=0):
        """Recursively flatten all keywords including nested ones"""
        keywords_list = []

        keyword_info = {
            "name": kw.get("keyword_name", "Unknown"),
            "owner": kw.get("keyword_owner", "Unknown"),
            "status": kw.get("status", "UNKNOWN"),
            "duration": kw.get("duration", 0.0),
            "start_time": kw.get("start_time", ""),
            "message": kw.get("message", ""),
            "depth": depth,
            "row_num": row_num
        }
        keywords_list.append(keyword_info)

        # Process nested keywords
        for nested_kw in kw.get("keywords", []):
            nested_keywords = extract_all_keywords_flat(nested_kw, depth + 1, row_num + len(keywords_list))
            keywords_list.extend(nested_keywords)

        return keywords_list

    result = []
    row_number = 1

    for suite in data:
        for test_case in suite["test_cases"]:
            # Extract all keywords for this test
            all_keywords = []
            temp_row_num = row_number
            for step in test_case["steps"]:
                keywords = extract_all_keywords_flat(step, 0, temp_row_num)
                all_keywords.extend(keywords)
                temp_row_num += len(keywords)

            # Calculate overall status
            failed_keywords = [kw for kw in all_keywords if kw["status"] == "FAIL"]
            passed_keywords = [kw for kw in all_keywords if kw["status"] == "PASS"]
            overall_status = "FAIL" if len(failed_keywords) > 0 else "PASS"

            # Add keyword rows
            for idx, keyword in enumerate(all_keywords):
                indent = "  " * keyword["depth"]

                # Create failure indicator
                is_failed = keyword["status"] == "FAIL"
                failure_indicator = "❌ FAILED" if is_failed else ""
                failure_link = f"Row #{row_number}" if is_failed else ""

                row = {
                    "row_num": row_number,
                    "test_id": test_case["id"],
                    "test_name": test_case["name"],
                    "item_type": "Step",
                    "name": f"{indent}{keyword['name']}",
                    "owner": keyword["owner"],
                    "status": keyword["status"],
                    "duration": round(keyword["duration"], 4),
                    "message": keyword["message"][:100] if keyword["message"] else "",
                    "overall_test_status": "",
                    "failed_step_names": "",
                    "failure_indicator": failure_indicator,
                    "failure_location": failure_link,
                    "is_failed": is_failed
                }
                result.append(row)
                row_number += 1

            # Add summary row with detailed failure info
            failed_step_details = []
            for kw in failed_keywords[:5]:  # Show up to 5 failed steps
                failed_step_details.append({
                    "name": kw["name"],
                    "row": kw.get("row_num", ""),
                    "message": kw["message"][:50] if kw["message"] else "No error message"
                })

            failed_step_names = ", ".join([f"{kw['name']} (Row #{kw.get('row_num', '')})" for kw in failed_keywords[:3]])
            if len(failed_keywords) > 3:
                failed_step_names += f" ... and {len(failed_keywords) - 3} more"

            # Create detailed failure summary
            failure_details = ""
            if failed_keywords:
                failure_details = " | FAILURES: " + "; ".join([f"{kw['name']}" for kw in failed_keywords[:3]])

            summary_row = {
                "row_num": row_number,
                "test_id": test_case["id"],
                "test_name": test_case["name"],
                "item_type": "SUMMARY",
                "name": f"━━━━━ {test_case['id']} SUMMARY ━━━━━",
                "owner": "RESULT",
                "status": overall_status,
                "duration": round(test_case["duration"], 2),
                "message": f"Total: {len(all_keywords)} | Passed: {len(passed_keywords)} | Failed: {len(failed_keywords)}{failure_details}",
                "overall_test_status": overall_status,
                "failed_step_names": failed_step_names if failed_keywords else "None",
                "failure_indicator": "⚠️ TEST FAILED" if failed_keywords else "✅ ALL PASSED",
                "failure_location": f"{len(failed_keywords)} step(s) failed" if failed_keywords else "",
                "is_failed": len(failed_keywords) > 0
            }
            result.append(summary_row)
            row_number += 1

    return jsonify({
        "status": "success",
        "count": len(result),
        "data": result
    })

@app.route('/api/robot/keywords/simple', methods=['GET'])
def get_keywords_simple():
    """Get simple keyword list with @name, @owner, @status"""
    data = get_all_robot_data()

    def extract_keywords_recursive(kw, test_id, test_name, suite_name):
        """Recursively extract keyword information"""
        keywords_list = []

        keyword_info = {
            "name": kw.get("keyword_name", "Unknown"),
            "owner": kw.get("keyword_owner", "Unknown"),
            "status": kw.get("status", "UNKNOWN"),
            "duration": kw.get("duration", 0.0),
            "test_id": test_id,
            "test_case": test_name,
            "suite": suite_name,
            "arguments": kw.get("arguments", []),
            "variables": kw.get("variables", [])
        }
        keywords_list.append(keyword_info)

        # Process nested keywords
        for nested_kw in kw.get("keywords", []):
            nested_keywords = extract_keywords_recursive(nested_kw, test_id, test_name, suite_name)
            keywords_list.extend(nested_keywords)

        return keywords_list

    all_keywords = []

    for suite in data:
        for test_case in suite["test_cases"]:
            for step in test_case["steps"]:
                keywords = extract_keywords_recursive(step, test_case["id"], test_case["name"], suite["name"])
                all_keywords.extend(keywords)

    return jsonify({
        "status": "success",
        "count": len(all_keywords),
        "data": all_keywords
    })

@app.route('/api/robot/steps', methods=['GET'])
def get_steps():
    """Get detailed step/keyword execution data"""
    # Get filter parameters
    keyword = request.args.get('keyword', '').lower()
    status = request.args.get('status', '').lower()
    suite_id = request.args.get('suite', '')

    data = get_all_robot_data()

    all_steps = []

    for suite in data:
        # Filter by suite if specified
        if suite_id and suite["id"] != suite_id:
            continue

        for test_case in suite["test_cases"]:
            for step in test_case["steps"]:
                # Apply keyword filter
                if keyword and keyword not in step["keyword_name"].lower():
                    continue

                # Apply status filter
                if status and status != 'all' and step["status"].lower() != status:
                    continue

                step_data = {
                    "suite": suite["name"],
                    "suite_id": suite["id"],
                    "test_case": test_case["name"],
                    "test_id": test_case["id"],
                    "name": step["keyword_name"],
                    "owner": step["keyword_owner"],
                    "keyword": step["keyword_name"],
                    "library": step["keyword_library"],
                    "status": step["status"],
                    "duration": step["duration"],
                    "start_time": step["start_time"],
                    "message": step["message"],
                    "variables": step["variables"],
                    "arguments": step["arguments"]
                }

                all_steps.append(step_data)

    return jsonify({
        "status": "success",
        "count": len(all_steps),
        "filters": {
            "keyword": keyword,
            "status": status,
            "suite": suite_id
        },
        "data": all_steps
    })

@app.route('/api/robot/keywords', methods=['GET'])
def get_keywords():
    """Get keyword usage statistics"""
    data = get_all_robot_data()

    keyword_stats = defaultdict(lambda: {
        "count": 0,
        "passed": 0,
        "failed": 0,
        "total_time": 0.0,
        "owners": set(),
        "libraries": set(),
        "test_cases": set()
    })

    for suite in data:
        for test_case in suite["test_cases"]:
            for step in test_case["steps"]:
                kw_name = step["keyword_name"]
                kw_stats = keyword_stats[kw_name]

                kw_stats["count"] += 1
                kw_stats["owners"].add(step["keyword_owner"])
                kw_stats["libraries"].add(step["keyword_library"])
                kw_stats["test_cases"].add(f"{suite['name']} - {test_case['name']}")
                kw_stats["total_time"] += step["duration"]

                if step["status"] == "PASS":
                    kw_stats["passed"] += 1
                elif step["status"] == "FAIL":
                    kw_stats["failed"] += 1

    # Convert to list and add calculated fields
    keywords_list = []
    for kw_name, stats in keyword_stats.items():
        keywords_list.append({
            "keyword": kw_name,
            "name": kw_name,
            "count": stats["count"],
            "passed": stats["passed"],
            "failed": stats["failed"],
            "success_rate": (stats["passed"] / stats["count"]) * 100 if stats["count"] > 0 else 0,
            "avg_duration": stats["total_time"] / stats["count"] if stats["count"] > 0 else 0,
            "total_time": stats["total_time"],
            "owners": list(stats["owners"]),
            "libraries": list(stats["libraries"]),
            "test_case_count": len(stats["test_cases"])
        })

    # Sort by count (most used first)
    keywords_list.sort(key=lambda x: x["count"], reverse=True)

    return jsonify({
        "status": "success",
        "count": len(keywords_list),
        "data": keywords_list
    })

@app.route('/api/robot/variables', methods=['GET'])
def get_variables():
    """Get variable usage statistics"""
    data = get_all_robot_data()

    variable_stats = defaultdict(lambda: {
        "count": 0,
        "values": set(),
        "test_cases": set(),
        "suites": set()
    })

    for suite in data:
        for test_case in suite["test_cases"]:
            for step in test_case["steps"]:
                for var in step["variables"]:
                    var_stats = variable_stats[var]
                    var_stats["count"] += 1
                    var_stats["suites"].add(suite["name"])
                    var_stats["test_cases"].add(f"{suite['name']} - {test_case['name']}")

                    # Try to extract value from message
                    if step["message"] and f"{var} = " in step["message"]:
                        value = step["message"].split(f"{var} = ")[-1].strip()
                        var_stats["values"].add(value)

    variables_list = []
    for var_name, stats in variable_stats.items():
        variables_list.append({
            "variable": var_name,
            "count": stats["count"],
            "values": list(stats["values"]),
            "value_count": len(stats["values"]),
            "test_case_count": len(stats["test_cases"]),
            "suite_count": len(stats["suites"]),
            "suites": list(stats["suites"])
        })

    # Sort by count (most used first)
    variables_list.sort(key=lambda x: x["count"], reverse=True)

    return jsonify({
        "status": "success",
        "count": len(variables_list),
        "data": variables_list
    })

@app.route('/api/robot/performance', methods=['GET'])
def get_performance():
    """Get performance metrics and trends"""
    data = get_all_robot_data()

    performance_data = {
        "total_suites": len(data),
        "total_test_cases": sum(suite["metrics"]["total_tests"] for suite in data),
        "total_steps": sum(suite["metrics"]["test_steps"] for suite in data),
        "total_keywords": sum(suite["metrics"]["keywords_executed"] for suite in data),
        "overall_pass_rate": 0,
        "overall_fail_rate": 0,
        "execution_time_distribution": {
            "fast": 0,
            "medium": 0,
            "slow": 0
        },
        "slowest_steps": [],
        "fastest_steps": []
    }

    # Calculate overall pass/fail rates
    total_passed = sum(suite["metrics"]["passed"] for suite in data)
    total_failed = sum(suite["metrics"]["failed"] for suite in data)
    total_tests = performance_data["total_test_cases"]

    if total_tests > 0:
        performance_data["overall_pass_rate"] = (total_passed / total_tests) * 100
        performance_data["overall_fail_rate"] = (total_failed / total_tests) * 100

    # Analyze step durations
    all_steps = []
    for suite in data:
        for test_case in suite["test_cases"]:
            for step in test_case["steps"]:
                all_steps.append({
                    "duration": step["duration"],
                    "keyword": step["keyword_name"],
                    "owner": step["keyword_owner"],
                    "test_case": test_case["name"],
                    "suite": suite["name"]
                })

    # Categorize by duration
    for step in all_steps:
        duration = step["duration"]
        if duration < 0.01:
            performance_data["execution_time_distribution"]["fast"] += 1
        elif duration < 0.1:
            performance_data["execution_time_distribution"]["medium"] += 1
        else:
            performance_data["execution_time_distribution"]["slow"] += 1

    # Get top 5 slowest and fastest steps
    all_steps.sort(key=lambda x: x["duration"], reverse=True)
    performance_data["slowest_steps"] = all_steps[:5]

    all_steps.sort(key=lambda x: x["duration"])
    performance_data["fastest_steps"] = all_steps[:5]

    return jsonify({
        "status": "success",
        "data": performance_data
    })

@app.route('/api/robot/steps/detailed', methods=['GET'])
def get_detailed_steps():
    """Get detailed step execution with nested keywords"""
    data = get_all_robot_data()

    def flatten_keywords(kw, parent_name="", depth=0):
        """Recursively flatten nested keywords"""
        steps = []

        step_info = {
            "parent_keyword": parent_name,
            "name": kw["keyword_name"],
            "owner": kw["keyword_owner"],
            "keyword": kw["keyword_name"],
            "library": kw["keyword_library"],
            "status": kw["status"],
            "duration": kw["duration"],
            "start_time": kw["start_time"],
            "message": kw["message"],
            "arguments": ", ".join(kw["arguments"]),
            "variables": ", ".join(kw["variables"]),
            "depth": depth,
            "has_nested": len(kw.get("keywords", [])) > 0
        }
        steps.append(step_info)

        # Process nested keywords
        for nested_kw in kw.get("keywords", []):
            nested_steps = flatten_keywords(nested_kw, kw["keyword_name"], depth + 1)
            steps.extend(nested_steps)

        return steps

    all_detailed_steps = []

    for suite in data:
        for test_case in suite["test_cases"]:
            for step in test_case["steps"]:
                flattened = flatten_keywords(step)
                for detailed_step in flattened:
                    detailed_step.update({
                        "suite": suite["name"],
                        "test_case": test_case["name"],
                        "test_id": test_case["id"]
                    })
                    all_detailed_steps.append(detailed_step)

    return jsonify({
        "status": "success",
        "count": len(all_detailed_steps),
        "data": all_detailed_steps
    })

@app.route('/api/robot/clients', methods=['GET'])
def get_clients():
    """Get client information from for loops"""
    data = get_all_robot_data()

    all_clients = []
    for suite in data:
        all_clients.extend(suite.get("clients", []))

    return jsonify({
        "status": "success",
        "count": len(all_clients),
        "data": all_clients
    })

@app.route('/api/robot/refresh', methods=['POST'])
def refresh_cache():
    """Force refresh of cached data"""
    # Clear cache
    try:
        if os.path.exists(CACHE_FILE):
            os.remove(CACHE_FILE)
    except Exception as e:
        print(f"Error clearing cache: {e}")

    # Get fresh data
    data = get_all_robot_data(force_refresh=True)

    return jsonify({
        "status": "success",
        "message": "Cache refreshed",
        "suites_loaded": len(data)
    })

@app.route('/', methods=['GET'])
def index():
    """API documentation endpoint"""
    return jsonify({
        "service": "Robot Framework to Grafana Integration API",
        "version": "2.1",
        "format": "JSON",
        "endpoints": {
            "GET /api/robot/suites": "List all test suites",
            "GET /api/robot/suite/<id>": "Get suite details",
            "GET /api/robot/test/summary": "Get test case summary (s1-t1, s1-t2, etc.)",
            "GET /api/robot/test/details": "Get hierarchical test+keyword details (for grouped tables)",
            "GET /api/robot/test/grouped": "Get test with steps + summary rows (RECOMMENDED)",
            "GET /api/robot/clients": "Get client information from for loops",
            "GET /api/robot/metrics": "Get metrics with filters",
            "GET /api/robot/steps": "Get step/keyword data with @name, @owner, @status",
            "GET /api/robot/keywords": "Get keyword statistics",
            "GET /api/robot/keywords/simple": "Get simple keyword list (@name, @owner, @status)",
            "GET /api/robot/variables": "Get variable statistics",
            "GET /api/robot/performance": "Get performance metrics",
            "GET /api/robot/steps/detailed": "Get detailed nested keywords",
            "POST /api/robot/refresh": "Refresh cached data"
        },
        "filters": {
            "status": "pass|fail|all",
            "min_duration": "float (seconds)",
            "max_duration": "float (seconds)",
            "keyword": "string",
            "suite": "suite_id"
        }
    })

if __name__ == '__main__':
    print("=" * 60)
    print("Robot Framework JSON to Grafana Integration API")
    print("=" * 60)
    print(f"Report File: {ROBOT_REPORT_FILE}")
    print(f"Cache File: {CACHE_FILE}")
    print(f"Cache TTL: {CACHE_TTL} seconds")
    print(f"API Port: {PORT}")
    print()
    print("Available Endpoints:")
    print("  GET  /                              - API documentation")
    print("  GET  /api/robot/suites              - List all test suites")
    print("  GET  /api/robot/suite/<id>          - Get suite details")
    print("  GET  /api/robot/test/summary        - Get test case summary (s1-t1, s1-t2, etc.)")
    print("  GET  /api/robot/test/details        - Get hierarchical test+keyword details")
    print("  GET  /api/robot/test/grouped        - Get test with steps + summary (RECOMMENDED)")
    print("  GET  /api/robot/clients             - Get client information from for loops")
    print("  GET  /api/robot/metrics             - Get metrics with filters")
    print("  GET  /api/robot/steps               - Get step/keyword data")
    print("  GET  /api/robot/keywords            - Get keyword statistics")
    print("  GET  /api/robot/keywords/simple     - Get simple keyword list")
    print("  GET  /api/robot/variables           - Get variable statistics")
    print("  GET  /api/robot/performance         - Get performance metrics")
    print("  GET  /api/robot/steps/detailed      - Get detailed nested keywords")
    print("  POST /api/robot/refresh             - Refresh cached data")
    print()
    print("Example Queries:")
    print("  # Get test with steps + summary (BEST for your use case)")
    print("  curl http://localhost:5000/api/robot/test/grouped")
    print()
    print("  # Get test case summary (s1-t1, s1-t2, etc.)")
    print("  curl http://localhost:5000/api/robot/test/summary")
    print()
    print("  # Get all steps with @name, @owner, @status")
    print("  curl http://localhost:5000/api/robot/steps")
    print()
    print("  # Get detailed nested keywords")
    print("  curl http://localhost:5000/api/robot/steps/detailed")
    print()
    print("Starting Flask server...")
    print("=" * 60)

    # Start the Flask app
    app.run(host='0.0.0.0', port=PORT, debug=True)

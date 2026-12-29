import io
import os
import sys
import unittest

sys.path.insert(0, os.path.abspath(os.path.join(os.path.dirname(__file__), '..')))

from app import app


class ApiProductionSafetyTests(unittest.TestCase):
    def setUp(self):
        app.config['TESTING'] = True
        self.client = app.test_client()

    def test_workspaces_are_isolated_between_clients(self):
        first = app.test_client()
        second = app.test_client()

        first_response = first.get('/api/sample/students')
        second_response = second.get('/api/data')

        self.assertEqual(first_response.status_code, 200)
        self.assertEqual(second_response.status_code, 200)
        self.assertEqual(second_response.get_json()['count'], 0)
        self.assertEqual(first.get('/api/data').get_json()['count'], 50)

    def test_upload_rejects_payload_over_size_limit(self):
        response = self.client.post(
            '/api/upload',
            data={'file': (io.BytesIO(b'x' * (5 * 1024 * 1024 + 1)), 'large.csv')},
            content_type='multipart/form-data',
        )

        self.assertEqual(response.status_code, 413)
        self.assertIn('5 MB', response.get_json()['error'])

    def test_health_is_available_and_unknown_api_route_is_not_spa(self):
        self.assertEqual(self.client.get('/api/health').status_code, 200)
        self.assertEqual(self.client.get('/api/not-a-route').status_code, 404)


if __name__ == '__main__':
    unittest.main()

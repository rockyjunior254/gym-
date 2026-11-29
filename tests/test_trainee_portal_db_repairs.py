#!/usr/bin/env python3
import unittest
import uuid
from app import create_app
from app.services.repository import GymRepository
from app.services.supabase_client import db_service

class TraineePortalDatabaseRepairTestSuite(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = create_app()
        cls.app.config['TESTING'] = True
        cls.app.config['WTF_CSRF_ENABLED'] = False
        cls.client = cls.app.test_client()

        # Find or use real member account
        if db_service.is_configured:
            m_res = db_service.get_table('profiles').select('*').eq('role', 'member').limit(1).execute()
            if m_res.data:
                cls.member = m_res.data[0]
            else:
                cls.member = {'id': 'a232d420-da81-447c-b2e2-6eb1ad21c1ab', 'email': 'rockyjunior254@gmail.com', 'full_name': 'Rocky Junior', 'role': 'member'}
        else:
            cls.member = {'id': 'a232d420-da81-447c-b2e2-6eb1ad21c1ab', 'email': 'rockyjunior254@gmail.com', 'full_name': 'Rocky Junior', 'role': 'member'}

    def setUp(self):
        with self.client.session_transaction() as sess:
            sess['user'] = {
                'id': self.member['id'],
                'email': self.member['email'],
                'full_name': self.member['full_name'],
                'role': 'member'
            }

    def test_01_pro_shop_uuid_product_order(self):
        """Verify that products have real database UUIDs and placing an order uses real UUID without 22P02 error."""
        products = GymRepository.get_store_products()
        self.assertTrue(len(products) > 0, "Store products must not be empty")

        product = products[0]
        # Validate that product id is a valid UUID
        try:
            prod_uuid = uuid.UUID(str(product['id']))
            self.assertEqual(str(prod_uuid), str(product['id']))
        except ValueError:
            self.fail(f"Product ID '{product['id']}' is not a valid UUID")

        # Test POST /member/store/order
        response = self.client.post('/member/store/order', data={
            'product_id': product['id'],
            'quantity': 1,
            'selected_size': 'Standard',
            'pickup_notes': 'Automated Test Order Verification'
        }, follow_redirects=True)

        self.assertEqual(response.status_code, 200)
        self.assertNotIn(b'invalid input syntax for type uuid', response.data)
        self.assertIn(b'reserved! STRICT CASH ON COLLECTION', response.data)

        # Cleanup
        orders = GymRepository.get_member_store_orders(self.member['id'])
        self.assertTrue(len(orders) > 0)
        latest_order = orders[0]
        db_service.get_table('store_orders').delete().eq('id', latest_order['id']).execute()

    def test_02_equipment_reservation(self):
        """Verify that equipment reservation succeeds without RLS 42501 error and preserves relationships."""
        equipment = GymRepository.get_all_equipment()
        self.assertTrue(len(equipment) > 0, "Gym equipment must not be empty")

        item = equipment[0]
        item_uuid = uuid.UUID(str(item['id']))
        self.assertEqual(str(item_uuid), str(item['id']))

        # Test POST /member/gear/reserve
        response = self.client.post('/member/gear/reserve', data={
            'equipment_id': item['id'],
            'reservation_date': '2026-11-29',
            'start_time': '16:00',
            'duration_minutes': 60,
            'notes': 'Test automated equipment reservation'
        }, follow_redirects=True)

        self.assertEqual(response.status_code, 200)
        self.assertNotIn(b'violates row-level security policy', response.data)
        self.assertIn(b'Equipment reserved! Check in at the gear desk.', response.data)

        # Cleanup
        reservations = GymRepository.get_member_equipment_reservations(self.member['id'])
        self.assertTrue(len(reservations) > 0)
        latest_res = reservations[0]
        db_service.get_table('equipment_reservations').delete().eq('id', latest_res['id']).execute()

    def test_03_facility_service_inquiry(self):
        """Verify that service inquiry submission succeeds without RLS 42501 error and preserves relationships."""
        services = GymRepository.get_published_services()
        self.assertTrue(len(services) > 0, "Services must not be empty")

        srv = services[0]
        srv_uuid = uuid.UUID(str(srv['id']))
        self.assertEqual(str(srv_uuid), str(srv['id']))

        # Test POST /member/services/inquire
        response = self.client.post('/member/services/inquire', data={
            'service_id': srv['id'],
            'preferred_date': '2026-12-05',
            'preferred_time': '11:00',
            'notes': 'Test automated service inquiry'
        }, follow_redirects=True)

        self.assertEqual(response.status_code, 200)
        self.assertNotIn(b'violates row-level security policy', response.data)
        self.assertIn(b'Service consultation request sent!', response.data)

        # Cleanup
        inquiries = GymRepository.get_member_service_inquiries(self.member['id'])
        self.assertTrue(len(inquiries) > 0)
        latest_inq = inquiries[0]
        db_service.get_table('service_inquiries').delete().eq('id', latest_inq['id']).execute()

if __name__ == '__main__':
    unittest.main()

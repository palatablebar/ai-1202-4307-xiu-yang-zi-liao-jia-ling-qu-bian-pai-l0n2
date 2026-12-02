from tests import Workspace


class TestBatchAllocation(Workspace):
    def order(self, request, **facts):
        message = {**self.case['normal'], 'request': request}
        message['facts'] = {**self.case['normal']['facts'], **facts}
        return message

    def keys(self, decision):
        return [row['key'] for row in decision['rows']]

    def remaining(self, decision, target):
        return next(row['details']['remaining'] for row in decision['rows'] if row['key'] == target)

    def install(self):
        self.install_catalog()
        self.install_observations()

    def test_batch_allocates_in_receipt_order_and_keeps_reserve(self):
        # desk-a stock 12: each order takes 2 and 2 must remain, so only the
        # first five orders can be served; later orders see the depletion.
        self.install()
        batch = self.desk.lookup_many({'queries': [self.order(f'claim-{i}') for i in range(8)]}, self.reader)
        decisions = batch['decisions']
        for index in range(5):
            self.assertIn('desk-a', self.keys(decisions[index]))
        self.assertEqual([self.remaining(d, 'desk-a') for d in decisions[:5]], [12, 10, 8, 6, 4])
        for index in range(5, 8):
            self.assertNotIn('desk-a', self.keys(decisions[index]))
            self.assertIn('READING_PACKET_STOCK_LOW', decisions[index]['filters'])
        # desk-b stock 9 runs out after three orders under the same rule.
        for index in range(3):
            self.assertIn('desk-b', self.keys(decisions[index]))
        for index in range(3, 8):
            self.assertNotIn('desk-b', self.keys(decisions[index]))

    def test_oversized_order_is_capped_and_cannot_hog_the_batch(self):
        # bundles above claim_cap are refused outright and consume nothing.
        self.install()
        big = self.order('big-claim', bundles=5)
        batch = self.desk.lookup_many({'queries': [big, self.order('regular-1'), self.order('regular-2')]}, self.reader)
        self.assertEqual(batch['decisions'][0]['rows'], [])
        self.assertEqual(batch['decisions'][0]['filters'].get('READING_PACKET_STOCK_LOW'), 2)
        self.assertIn('desk-a', self.keys(batch['decisions'][1]))
        self.assertIn('desk-a', self.keys(batch['decisions'][2]))

    def test_front_desk_hold_and_batch_orders_share_one_ledger(self):
        # A 6-copy front-desk reservation leaves 6; only two 2-copy orders fit
        # before the 2-copy reserve would be breached.
        self.install()
        self.desk.update({'event': 'front-hold', 'kind': 'reservation', 'target': 'desk-a', 'revision': 1,
                          'at': self.at, 'data': {'request': 'front-desk', 'opens': self.at,
                                                  'closes': self.at + 500, 'units': 6}})
        batch = self.desk.lookup_many({'queries': [self.order(f'claim-{i}') for i in range(4)]}, self.reader)
        served = [index for index, decision in enumerate(batch['decisions']) if 'desk-a' in self.keys(decision)]
        self.assertEqual(served, [0, 1])
        self.assertIn('READING_PACKET_STOCK_LOW', batch['decisions'][2]['filters'])

    def test_blocked_listing_leaves_recall_and_ranking_for_whole_batch(self):
        # Once discontinued, a stocked listing is out of every order's recall
        # pool and ranking in the batch.
        self.install()
        self.desk.update({'event': 'halt-desk-a', 'kind': 'block', 'target': 'desk-a', 'revision': 1,
                          'at': self.at, 'data': {}})
        batch = self.desk.lookup_many({'queries': [self.order(f'claim-{i}') for i in range(3)]}, self.reader)
        for decision in batch['decisions']:
            self.assertNotIn('desk-a', self.keys(decision))
            self.assertEqual(decision['metrics']['indexed'], 2)
            self.assertIn('desk-b', self.keys(decision))

    def test_batch_uses_current_edition_after_publish_and_rollback(self):
        self.install()
        self.desk.stage(self.case['delta'])
        self.desk.release({'expected': 1, 'batch': self.case['delta']['batch'], 'aliases': self.case['aliases_next']})
        batch = self.desk.lookup_many({'queries': [self.order('claim-1'), self.order('claim-2')]}, self.reader)
        self.assertEqual(batch['edition'], 2)
        for decision in batch['decisions']:
            self.assertEqual(set(decision['versions'].values()), {2})
        self.desk.restore({'expected': 2, 'target': 1})
        again = self.desk.lookup_many({'queries': [self.order('claim-3'), self.order('claim-4')]}, self.reader)
        self.assertEqual(again['edition'], 3)
        for decision in again['decisions']:
            self.assertEqual(set(decision['versions'].values()), {3})

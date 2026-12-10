import unittest
from types import SimpleNamespace
from sorter.review import Review


class ReviewTests(unittest.TestCase):
    def setUp(self):
        self.review = Review([SimpleNamespace(start=i in (0,3,5),name="SAME" if i!=3 else "OTHER")
                              for i in range(8)])
        self.a,self.b,self.c = self.review.jobs

    def test_multi_select_to_nonadjacent_duplicate(self):
        self.review.move(self.a,self.c,[2,0])
        self.assertEqual(self.a.members,[1])
        self.assertEqual(self.c.members,[0,2,5,6,7])
        self.assertEqual(len(self.review.assignments(8)),8)

    def test_merge_and_split_after_move(self):
        self.review.move(self.a,self.c,self.a.members)
        new = self.review.split(self.c,5,"return visit")
        self.assertEqual(new.name,"return visit")
        self.assertEqual(self.review.jobs,[self.b,self.c,new])
        self.assertEqual(new.members,[5,6,7])
        self.assertEqual(self.review.assignments(8),[self.c]*3+[self.b]*2+[new]*3)

    def test_split_rejects_empty_name_or_first_photo_before_mutation(self):
        before = self.review.assignments(8)
        for index,name in [(1,"   "),(0,"Visit")]:
            with self.assertRaises(ValueError):
                self.review.split(self.a,index,name)
            self.assertEqual(self.review.jobs,[self.a,self.b,self.c])
            self.assertEqual(self.review.assignments(8),before)

    def test_invalid_move_preserves_both_jobs(self):
        with self.assertRaises(ValueError):
            self.review.move(self.a,self.c,[0,7])
        self.assertEqual(self.a.members,[0,1,2])
        self.assertEqual(self.c.members,[5,6,7])

    def test_failed_start_keeps_jobs_and_members(self):
        before = self.review.assignments(8)
        for name, indices in [("   ",[0]),("Test",[]),("Test",[0,5])]:
            with self.assertRaises(ValueError):
                self.review.start_job(self.a,indices,name)
            self.assertEqual(self.review.jobs,[self.a,self.b,self.c])
            self.assertEqual(self.review.assignments(8),before)

    def test_duplicated_or_missing_assignments_fail(self):
        self.c.members.append(0)
        with self.assertRaises(ValueError):
            self.review.assignments(8)
        self.c.members.pop()
        self.c.members.pop()
        with self.assertRaises(ValueError):
            self.review.assignments(8)
